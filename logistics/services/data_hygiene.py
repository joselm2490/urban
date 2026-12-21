from django.db import transaction
from django.db.models import F

from logistics.models import Branch, Client, Invoice, Organization, Shipment, ShipmentLeg, User
from logistics.utils.phone_utils import normalize_ve_phone

_HYGIENE_RAN = False


def repair_routes_and_phones():
    """
    Idempotently repair:
    1. Any Shipment whose origin_branch == destination_branch (reassigns a distinct active branch
       for the same tenant, updates destination coords/address, and fixes degenerate legs).
    2. Any ShipmentLeg whose from_branch == to_branch.
    3. All Venezuelan phone numbers across Clients, Shipments, Invoices, Branches, Users, and Organizations
       into canonical 'XXXX-XXXXXXX' format.
    """
    stats = {
        'shipments_route_fixed': 0,
        'legs_fixed': 0,
        'clients_phones_fixed': 0,
        'shipments_phones_fixed': 0,
        'invoices_phones_fixed': 0,
        'branches_phones_fixed': 0,
        'users_phones_fixed': 0,
        'orgs_phones_fixed': 0,
    }

    with transaction.atomic():
        # 1. Fix shipments where origin_branch == destination_branch
        bad_shipments = list(
            Shipment.all_objects.select_related('origin_branch', 'destination_branch')
            .filter(origin_branch_id__isnull=False, destination_branch_id=F('origin_branch_id'))
        )
        for s in bad_shipments:
            alt_branch = (
                Branch.all_objects.filter(tenant_id=s.tenant_id, active=True)
                .exclude(pk=s.origin_branch_id)
                .order_by('-is_hub', 'id')
                .first()
            )
            if not alt_branch:
                continue
            s.destination_branch = alt_branch
            update_fields = ['destination_branch', 'destination_address', 'current_branch']
            if alt_branch.location:
                s.destination_location = alt_branch.location
                update_fields.append('destination_location')
            s.destination_address = f"Retiro en {alt_branch.name} — {alt_branch.address}"
            if s.status in ('at_destination_branch', 'delivered'):
                s.current_branch = alt_branch
                if alt_branch.location:
                    s.current_location = alt_branch.location
                    update_fields.append('current_location')
            s.save(update_fields=update_fields)
            stats['shipments_route_fixed'] += 1

        # 2. Fix degenerate ShipmentLegs (from_branch == to_branch)
        bad_legs = list(
            ShipmentLeg.all_objects.select_related('shipment__destination_branch')
            .filter(from_branch_id__isnull=False, to_branch_id=F('from_branch_id'))
        )
        for leg in bad_legs:
            dest_b = leg.shipment.destination_branch if leg.shipment_id else None
            if dest_b and dest_b.id != leg.from_branch_id:
                leg.to_branch = dest_b
                leg.save(update_fields=['to_branch'])
            else:
                leg.delete()
            stats['legs_fixed'] += 1

        # 3. Normalize phone numbers across all models
        for client in Client.all_objects.all().only('id', 'phone', 'phone_secondary'):
            new_p = normalize_ve_phone(client.phone)
            new_p2 = normalize_ve_phone(client.phone_secondary)
            if new_p != (client.phone or '') or new_p2 != (client.phone_secondary or ''):
                Client.all_objects.filter(pk=client.pk).update(phone=new_p, phone_secondary=new_p2)
                stats['clients_phones_fixed'] += 1

        for ship in Shipment.all_objects.all().only('id', 'sender_phone', 'recipient_phone'):
            new_sp = normalize_ve_phone(ship.sender_phone)
            new_rp = normalize_ve_phone(ship.recipient_phone)
            if new_sp != (ship.sender_phone or '') or new_rp != (ship.recipient_phone or ''):
                Shipment.all_objects.filter(pk=ship.pk).update(sender_phone=new_sp, recipient_phone=new_rp)
                stats['shipments_phones_fixed'] += 1

        for inv in Invoice.all_objects.all().only('id', 'client_phone'):
            new_cp = normalize_ve_phone(inv.client_phone)
            if new_cp != (inv.client_phone or ''):
                Invoice.all_objects.filter(pk=inv.pk).update(client_phone=new_cp)
                stats['invoices_phones_fixed'] += 1

        for br in Branch.all_objects.all().only('id', 'phone'):
            new_bp = normalize_ve_phone(br.phone)
            if new_bp != (br.phone or ''):
                Branch.all_objects.filter(pk=br.pk).update(phone=new_bp)
                stats['branches_phones_fixed'] += 1

        for usr in User.objects.all().only('id', 'phone'):
            new_up = normalize_ve_phone(usr.phone)
            if new_up != (usr.phone or ''):
                User.objects.filter(pk=usr.pk).update(phone=new_up)
                stats['users_phones_fixed'] += 1

        for org in Organization.objects.all().only('id', 'phone'):
            new_op = normalize_ve_phone(org.phone)
            if new_op != (org.phone or ''):
                Organization.objects.filter(pk=org.pk).update(phone=new_op)
                stats['orgs_phones_fixed'] += 1

    return stats


def ensure_data_hygiene_once():
    """Run repair_routes_and_phones() at most once per worker process."""
    global _HYGIENE_RAN
    if _HYGIENE_RAN:
        return
    try:
        repair_routes_and_phones()
        _HYGIENE_RAN = True
    except Exception:
        # Never break a user request if a table is still migrating
        pass
