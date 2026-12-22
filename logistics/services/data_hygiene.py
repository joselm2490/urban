from django.db import transaction
from django.db.models import F, Q

from logistics.models import (
    Branch,
    Client,
    DeliveryRoute,
    DispatchManifest,
    Invoice,
    InvoiceAuditLog,
    InvoicePayment,
    Organization,
    RouteStop,
    Shipment,
    ShipmentEvent,
    ShipmentLeg,
    ShipmentPiece,
    User,
    Vehicle,
)
from logistics.utils.phone_utils import normalize_ve_phone

_HYGIENE_RAN = False

DEPRECATED_BRANCH_CODES = ('URB-BQTO', 'URB-CLZ')


def purge_deprecated_branches(codes=DEPRECATED_BRANCH_CODES):
    """
    Idempotently remove deprecated branches (e.g. Barquisimeto URB-BQTO, Calabozo URB-CLZ)
    and all shipments, pieces, legs, events, invoices, payments, manifests, routes, vehicles,
    and branch staff tied to them so no broken references remain.
    """
    stats = {
        'branches_deleted': 0,
        'shipments_deleted': 0,
        'invoices_deleted': 0,
        'manifests_deleted': 0,
        'routes_deleted': 0,
        'vehicles_deleted': 0,
        'users_deleted': 0,
    }
    target_branches = list(
        Branch.all_objects.filter(code__in=codes).only('id', 'tenant_id', 'code')
    )
    if not target_branches:
        return stats

    target_ids = [b.id for b in target_branches]

    with transaction.atomic():
        # Map each affected tenant to a surviving fallback hub/branch
        tenant_fallback = {}
        for tid in {b.tenant_id for b in target_branches}:
            tenant_fallback[tid] = (
                Branch.all_objects.filter(tenant_id=tid, active=True)
                .exclude(id__in=target_ids)
                .order_by('-is_hub', 'id')
                .first()
            )

        # 1. Reassign any child branches whose parent_hub is being removed
        for child in Branch.all_objects.filter(parent_hub_id__in=target_ids).exclude(id__in=target_ids):
            child.parent_hub = tenant_fallback.get(child.tenant_id)
            child.save(update_fields=['parent_hub'])

        # 2. Identify all shipments tied to the target branches
        affected_shipment_ids = list(
            Shipment.all_objects.filter(
                Q(origin_branch_id__in=target_ids)
                | Q(destination_branch_id__in=target_ids)
                | Q(current_branch_id__in=target_ids)
                | Q(target_branch_id__in=target_ids)
            ).values_list('id', flat=True)
        )

        # 3. Identify and delete all invoices (+ payments & audit logs, which use PROTECT)
        affected_invoice_ids = set(
            Invoice.all_objects.filter(
                Q(branch_id__in=target_ids) | Q(shipment_id__in=affected_shipment_ids)
            ).values_list('id', flat=True)
        )
        if affected_invoice_ids:
            # Also include any credit/debit notes referencing those invoices
            extra_inv_ids = set(
                Invoice.all_objects.filter(affected_invoice_id__in=affected_invoice_ids).values_list('id', flat=True)
            )
            affected_invoice_ids |= extra_inv_ids
            InvoicePayment.all_objects.filter(invoice_id__in=affected_invoice_ids).delete()
            InvoiceAuditLog.all_objects.filter(invoice_id__in=affected_invoice_ids).delete()
            Invoice.all_objects.filter(affected_invoice_id__in=affected_invoice_ids).update(affected_invoice=None)
            stats['invoices_deleted'], _ = Invoice.all_objects.filter(id__in=affected_invoice_ids).delete()

        # 4. Delete route stops, shipment legs (PROTECT on Branch), events, pieces, and shipments
        RouteStop.all_objects.filter(
            Q(shipment_id__in=affected_shipment_ids) | Q(target_branch_id__in=target_ids)
        ).delete()
        ShipmentLeg.all_objects.filter(
            Q(shipment_id__in=affected_shipment_ids)
            | Q(from_branch_id__in=target_ids)
            | Q(to_branch_id__in=target_ids)
        ).delete()
        if affected_shipment_ids:
            ShipmentEvent.all_objects.filter(shipment_id__in=affected_shipment_ids).delete()
        ShipmentPiece.all_objects.filter(
            Q(shipment_id__in=affected_shipment_ids) | Q(current_branch_id__in=target_ids)
        ).delete()
        if affected_shipment_ids:
            stats['shipments_deleted'], _ = Shipment.all_objects.filter(id__in=affected_shipment_ids).delete()

        # 5. Delete manifests (PROTECT on Branch) and delivery routes originating at target branches
        stats['manifests_deleted'], _ = DispatchManifest.all_objects.filter(
            Q(from_branch_id__in=target_ids) | Q(to_branch_id__in=target_ids)
        ).delete()
        stats['routes_deleted'], _ = DeliveryRoute.all_objects.filter(
            origin_branch_id__in=target_ids
        ).delete()

        # 6. Reassign or remove clients scoped to target branches
        for client in Client.all_objects.filter(branch_id__in=target_ids):
            client.branch = tenant_fallback.get(client.tenant_id)
            client.save(update_fields=['branch'])

        # 7. Delete branch vehicles and non-superuser staff
        stats['vehicles_deleted'], _ = Vehicle.all_objects.filter(home_branch_id__in=target_ids).delete()
        for su in User.objects.filter(branch_id__in=target_ids, is_superuser=True):
            su.branch = tenant_fallback.get(su.tenant_id)
            su.save(update_fields=['branch'])
        stats['users_deleted'], _ = User.objects.filter(branch_id__in=target_ids, is_superuser=False).delete()

        # 8. Finally delete the target branches
        stats['branches_deleted'], _ = Branch.all_objects.filter(id__in=target_ids).delete()

    return stats


def repair_routes_and_phones():
    """
    Idempotently repair:
    0. Remove deprecated branches (URB-BQTO, URB-CLZ) and all their dependent records.
    1. Any Shipment whose origin_branch == destination_branch (reassigns a distinct active branch
       for the same tenant, updates destination coords/address, and fixes degenerate legs).
    2. Any ShipmentLeg whose from_branch == to_branch.
    3. All Venezuelan phone numbers across Clients, Shipments, Invoices, Branches, Users, and Organizations
       into canonical 'XXXX-XXXXXXX' format.
    """
    purge_stats = purge_deprecated_branches()
    stats = {
        **purge_stats,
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
