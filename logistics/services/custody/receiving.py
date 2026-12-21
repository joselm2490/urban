from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentEvent, ShipmentLeg, ShipmentPiece
from logistics.utils.audit_utils import append_history_log


from .helpers import can_confirm_warehouse_custody


@transaction.atomic
def warehouse_inspect_and_receive(
    *,
    shipment: Shipment,
    branch: Branch,
    custodian_user,
    condition_status: str = 'good',
    inspection_notes: str = '',
    receive_mode: str = 'auto',
    return_driver=None,
    received_piece_ids=None,
) -> dict:
    """
    Official Warehouse Custodian (`Depositario`) physical inspection & custody handoff.

    - `condition_status` in ('good', 'minor_issue'):
        Closes incoming leg, releases incoming driver, transfers custody to `branch`
        (`at_destination_branch` if final office, `at_relay_branch` if transshipment hub,
         or `returned_to_origin` if closing a damaged return leg at origin).
    - `condition_status == 'damaged'`:
        Marks incoming leg `rejected_damaged` (pinning responsibility on the incoming leg/driver),
        refuses forward delivery, and opens a return leg (`damaged_return`) back to `from_branch`
        (or `returned_to_origin` if already at origin).
    """
    if not can_confirm_warehouse_custody(custodian_user):
        raise PermissionDenied(
            'Solo un Depositario (o Gerente de Sucursal) puede revisar y confirmar la recepción física de paquetes.'
        )

    if shipment.status in ('delivered', 'cancelled'):
        raise ValidationError(f"La guía {shipment.tracking_code} ya se encuentra {shipment.get_status_display()}.")

    if condition_status not in ('good', 'minor_issue', 'damaged'):
        raise ValidationError('Estado físico inválido.')

    notes_clean = (inspection_notes or '').strip()
    if condition_status in ('minor_issue', 'damaged') and not notes_clean:
        raise ValidationError(
            'Debes detallar obligatoriamente la novedad o el daño observado en el acta de revisión.'
        )

    leg = (
        ShipmentLeg.all_objects.select_related('from_branch', 'to_branch', 'driver', 'vehicle')
        .filter(shipment=shipment, status__in=['in_transit', 'driver_arrived'])
        .order_by('-leg_number', '-id')
        .first()
    )

    if leg and leg.to_branch_id != branch.id and not custodian_user.is_super_admin:
        raise ValidationError(
            f"Este tramo va dirigido a {leg.to_branch.name}, no a {branch.name}."
        )

    if not leg:
        if shipment.current_branch_id == branch.id and shipment.status in ('at_destination_branch', 'at_relay_branch'):
            raise ValidationError(f"La guía {shipment.tracking_code} ya fue recibida en el depósito de {branch.name}.")
        # Synthesize leg for pre-existing in-transit shipments seeded before ShipmentLeg
        from_b = shipment.current_branch or shipment.origin_branch or branch
        leg = ShipmentLeg.all_objects.create(
            tenant=shipment.tenant,
            shipment=shipment,
            leg_number=ShipmentLeg.all_objects.filter(shipment=shipment).count() + 1,
            from_branch=from_b,
            to_branch=branch,
            driver=shipment.assigned_driver,
            vehicle=shipment.assigned_vehicle,
            status='in_transit',
            condition_status='pending',
        )

    now = timezone.now()
    prev_driver = leg.driver or shipment.assigned_driver
    prev_vehicle = leg.vehicle or shipment.assigned_vehicle
    driver_lbl = prev_driver.display_name if prev_driver else 'conductor externo'

    # Case 1: REJECTED DUE TO DAMAGE -> Return to sender/previous branch
    if condition_status == 'damaged':
        all_pieces = list(ShipmentPiece.all_objects.filter(shipment=shipment).order_by('piece_number', 'id'))
        received_set = {int(pid) for pid in received_piece_ids} if received_piece_ids is not None else None
        for p in all_pieces:
            if received_set is not None and p.id not in received_set:
                p.status = 'missing'
                p.current_branch = None
                p.inspection_notes = f"FALTANTE al rechazar Tramo #{leg.leg_number} en {branch.name} (Conductor: {driver_lbl})"[:255]
            else:
                p.status = 'damaged_rejected'
                p.current_branch = None
                p.inspection_notes = f"Rechazado por daño en {branch.name}: {notes_clean}"[:255]
            p.last_inspected_by = custodian_user
            p.last_inspected_at = now
            p.save(update_fields=['status', 'current_branch', 'last_inspected_by', 'last_inspected_at', 'inspection_notes', 'write_date'])

        leg.status = 'rejected_damaged'
        leg.condition_status = 'damaged'
        leg.received_by = custodian_user
        leg.received_at = now
        leg.inspection_notes = notes_clean
        leg.write_by = custodian_user
        leg.save()

        return_target = leg.from_branch if (leg.from_branch_id and leg.from_branch_id != branch.id) else shipment.origin_branch
        if branch.location:
            shipment.current_location = branch.location

        if not return_target or return_target.id == branch.id:
            shipment.status = 'returned_to_origin'
            shipment.current_branch = branch
            shipment.target_branch = None
            shipment.assigned_driver = None
            shipment.assigned_vehicle = None
            ev_title = f"Devuelto a origen con daño verificado en {branch.name}"
            ev_desc = (
                f"Depositario {custodian_user.display_name} registró daño físico al recibir de {driver_lbl}: "
                f"{notes_clean}."
            )
            shipment.history_log = append_history_log(shipment.history_log, ev_title, custodian_user)
            shipment.save()
            ShipmentEvent.all_objects.create(
                tenant=shipment.tenant,
                shipment=shipment,
                status=shipment.status,
                title=ev_title,
                description=ev_desc,
                location=branch.location or shipment.origin_location,
                location_label=f"Depósito {branch.name} ({branch.city})",
                create_by=custodian_user,
            )
            return {'leg': leg, 'return_leg': None, 'action': 'returned_at_origin'}

        # Create automatic return leg with incoming driver (or selected return_driver)
        eff_driver = return_driver or prev_driver
        ev_reject_title = f"RECHAZADO POR DAÑO en Depósito {branch.name} — Se devuelve a {return_target.name}"
        ev_reject_desc = (
            f"El Depositario {custodian_user.display_name} revisó el paquete entregado por {driver_lbl} "
            f"(procedente de {leg.from_branch.name}) y detectó daño físico: «{notes_clean}». "
            f"Se rechaza ingreso y se ordena devolución inmediata a {return_target.name}."
        )
        shipment.history_log = append_history_log(shipment.history_log, ev_reject_title, custodian_user)

        return_leg = None
        if eff_driver and getattr(eff_driver, 'role', None) == 'driver':
            return_leg = ShipmentLeg.all_objects.create(
                tenant=shipment.tenant,
                shipment=shipment,
                leg_number=ShipmentLeg.all_objects.filter(shipment=shipment).count() + 1,
                from_branch=branch,
                to_branch=return_target,
                driver=eff_driver,
                vehicle=prev_vehicle,
                dispatched_by=custodian_user,
                dispatched_at=now,
                dispatch_notes=f"Devolución por daño detectado en {branch.name}: {notes_clean}"[:255],
                status='in_transit',
                condition_status='pending',
                is_return_leg=True,
                create_by=custodian_user,
                write_by=custodian_user,
            )
            shipment.status = 'damaged_return'
            shipment.current_branch = None
            shipment.target_branch = return_target
            shipment.assigned_driver = eff_driver
            shipment.assigned_vehicle = prev_vehicle
        else:
            shipment.status = 'damaged_return'
            shipment.current_branch = branch
            shipment.target_branch = return_target
            shipment.assigned_driver = None
            shipment.assigned_vehicle = None

        shipment.save()
        ShipmentEvent.all_objects.create(
            tenant=shipment.tenant,
            shipment=shipment,
            status='damaged_return',
            title=ev_reject_title,
            description=ev_reject_desc,
            location=branch.location or shipment.origin_location,
            location_label=f"Depósito {branch.name} ({branch.city})",
            create_by=custodian_user,
        )
        return {'leg': leg, 'return_leg': return_leg, 'action': 'rejected_and_returning'}

    # Case 2: ACCEPTED INTO BRANCH CUSTODY ('good' or 'minor_issue')
    all_pieces = list(ShipmentPiece.all_objects.filter(shipment=shipment).order_by('piece_number', 'id'))
    missing_pieces = []
    if all_pieces:
        received_set = {int(pid) for pid in received_piece_ids} if received_piece_ids is not None else None
        for p in all_pieces:
            if p.status == 'missing':
                missing_pieces.append(p)
                continue
            if received_set is not None and p.id not in received_set:
                p.status = 'missing'
                p.current_branch = None
                p.last_inspected_by = custodian_user
                p.last_inspected_at = now
                p.inspection_notes = f"FALTANTE en Depósito {branch.name} • Tramo #{leg.leg_number} (Conductor: {driver_lbl})"[:255]
                p.save(update_fields=['status', 'current_branch', 'last_inspected_by', 'last_inspected_at', 'inspection_notes', 'write_date'])
                missing_pieces.append(p)
            else:
                p.status = 'received_ok' if condition_status == 'good' else 'received_observation'
                p.current_branch = branch
                p.last_inspected_by = custodian_user
                p.last_inspected_at = now
                p.inspection_notes = (notes_clean or f"Recibido en {branch.name}")[:255]
                p.save(update_fields=['status', 'current_branch', 'last_inspected_by', 'last_inspected_at', 'inspection_notes', 'write_date'])

    missing_alert_txt = ''
    if missing_pieces:
        missing_summary = ', '.join(
            f"Pieza #{p.piece_number} ({p.piece_code} • {p.weight_kg} kg)" for p in missing_pieces
        )
        missing_alert_txt = f"ALERTA FALTANTE: No llegó {missing_summary} (Tramo #{leg.leg_number} con {driver_lbl})."
        if condition_status == 'good':
            condition_status = 'minor_issue'
        notes_clean = f"{missing_alert_txt} {notes_clean}".strip()

    leg.status = 'received_ok' if condition_status == 'good' else 'received_observation'
    leg.condition_status = condition_status
    leg.received_by = custodian_user
    leg.received_at = now
    leg.inspection_notes = notes_clean or 'Recibido conforme y sin daños en revisión de depósito.'
    leg.write_by = custodian_user
    leg.save()

    shipment.current_branch = branch
    shipment.target_branch = None
    shipment.assigned_driver = None
    shipment.assigned_vehicle = None
    if branch.location:
        shipment.current_location = branch.location

    if prev_vehicle:
        still_busy = Shipment.all_objects.filter(
            assigned_vehicle=prev_vehicle,
            status__in=['assigned', 'in_transit', 'out_for_delivery', 'damaged_return'],
        ).exclude(pk=shipment.pk).exists()
        if not still_busy:
            prev_vehicle.status = 'available'
            prev_vehicle.save(update_fields=['status', 'write_date'])

    cond_txt = 'Conforme (Buen Estado)' if condition_status == 'good' else f"Con Observación ({notes_clean})"

    if leg.is_return_leg and shipment.origin_branch_id == branch.id:
        shipment.status = 'returned_to_origin'
        ev_title = f"Devolución recibida en Depósito Origen ({branch.name})"
        ev_desc = (
            f"Recibido por Depositario {custodian_user.display_name} de manos de {driver_lbl}. "
            f"Revisión: {cond_txt}. Paquete en resguardo de oficina origen."
        )
        action = 'returned_to_origin'
    elif leg.is_return_leg:
        shipment.status = 'damaged_return'
        ev_title = f"Devolución en tránsito recibida en Depósito {branch.name}"
        ev_desc = (
            f"Recibido por Depositario {custodian_user.display_name} (entregó {driver_lbl}). "
            f"Pendiente despacho de retorno hacia origen {shipment.origin_branch.name if shipment.origin_branch else ''}."
        )
        action = 'relay_return'
    else:
        is_final_dest = (
            receive_mode == 'final'
            or (receive_mode != 'relay' and shipment.destination_branch_id == branch.id)
        )
        if is_final_dest:
            shipment.status = 'at_destination_branch'
            shipment.remaining_distance_km = Decimal('0.00')
            shipment.remaining_eta_min = 0
            contact_ref = shipment.recipient_phone or shipment.recipient_email or shipment.recipient_name
            shipment.recipient_notified_at = timezone.now()
            shipment.recipient_notified_by = custodian_user
            shipment.recipient_notification_note = (
                f"Notificación enviada a {shipment.recipient_name} ({contact_ref}) — "
                f"Disponible para retiro en {branch.name} presentando C.I. y guía {shipment.tracking_code}."
            )[:255]
            ev_title = f"Recibido y verificado en Depósito Destino: {branch.name}"
            ev_desc = (
                f"Depositario {custodian_user.display_name} recibió de {driver_lbl} (Tramo #{leg.leg_number}) "
                f"• Estado físico: {cond_txt}. Receptor notificado para retiro en taquilla."
            )
            action = 'received_final'
        else:
            shipment.status = 'at_relay_branch'
            dest_lbl = shipment.destination_branch.name if shipment.destination_branch else shipment.destination_address
            ev_title = f"Recibido en Depósito de Transbordo: {branch.name}"
            ev_desc = (
                f"Depositario {custodian_user.display_name} recibió de {driver_lbl} (Tramo #{leg.leg_number} desde {leg.from_branch.city}) "
                f"• Estado físico: {cond_txt}. En custodia de depósito listo para relevo hacia {dest_lbl}."
            )
            action = 'received_relay'

    shipment.history_log = append_history_log(shipment.history_log, ev_title, custodian_user)
    shipment.save()

    ShipmentEvent.all_objects.create(
        tenant=shipment.tenant,
        shipment=shipment,
        status=shipment.status,
        title=ev_title,
        description=ev_desc,
        location=branch.location or shipment.current_location,
        location_label=f"Depósito {branch.name} ({branch.city})",
        create_by=custodian_user,
    )
    return {'leg': leg, 'return_leg': None, 'action': action, 'missing_pieces': missing_pieces}
