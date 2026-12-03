from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentEvent, ShipmentLeg, ShipmentPiece
from logistics.utils.audit_utils import append_history_log


def can_confirm_warehouse_custody(user) -> bool:
    """
    Only a Warehouse Custodian ('warehouse'), Branch Manager ('company_admin'),
    or SaaS Super Admin can inspect and confirm physical arrival at a branch.
    Drivers ('driver') and Counter Clerks ('dispatcher') NEVER can.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_super_admin:
        return True
    return user.role in ('warehouse', 'company_admin')


def recommend_next_hop_for_shipment(current_branch: Branch, destination_branch: Branch) -> dict:
    """
    Use multi-leg Hub & Spoke corridor planner (plus 60km secondary rule) to suggest
    the immediate next branch hop from `current_branch` toward `destination_branch`.
    """
    if not current_branch or not destination_branch or current_branch.id == destination_branch.id:
        return {'next_hop': None, 'reason': 'El paquete ya se encuentra en su oficina destino.'}

    eval_info = current_branch.evaluate_hub_and_spoke_route(destination_branch)
    # Also check multi-leg relay corridor across Distribution Centers (e.g. Valencia -> Barquisimeto -> Maracaibo)
    try:
        from logistics.services.pricing import plan_multi_leg_hub_route
        plan = plan_multi_leg_hub_route(current_branch.tenant, current_branch, destination_branch)
        legs = plan.get('legs') or []
        if legs:
            first_to_id = legs[0].get('to_id')
            if first_to_id and first_to_id != current_branch.id:
                hop = Branch.all_objects.filter(pk=first_to_id, active=True).first()
                if hop:
                    allowed, _ = current_branch.validate_dispatch_target(hop)
                    if allowed:
                        return {
                            'next_hop': hop,
                            'reason': plan.get('summary') or eval_info.get('reason', ''),
                        }
    except Exception:
        pass
    return eval_info


@transaction.atomic
def dispatch_shipment_leg(
    *,
    shipment: Shipment,
    from_branch: Branch,
    to_branch: Branch,
    driver,
    vehicle=None,
    actor=None,
    note: str = '',
    is_return_leg: bool = False,
) -> ShipmentLeg:
    """
    Dispatch a shipment on a new transport leg (`from_branch` -> `to_branch`) under `driver`'s custody.
    """
    if not from_branch or not to_branch:
        raise ValidationError('Debes indicar la sucursal de salida y la sucursal destino del tramo.')
    if from_branch.id == to_branch.id:
        raise ValidationError('La sucursal destino del tramo debe ser distinta a la sucursal actual.')
    if not driver or getattr(driver, 'role', None) != 'driver':
        raise ValidationError('Debes asignar un Conductor responsable para despachar el paquete.')

    if shipment.status in ('delivered', 'cancelled'):
        raise ValidationError(f"La guía {shipment.tracking_code} ya está {shipment.get_status_display()}.")

    # Ensure package is actually in custody of `from_branch` (cannot transship before Depositario receives it!)
    open_leg = (
        ShipmentLeg.all_objects.filter(shipment=shipment, status__in=['pending_driver_check', 'in_transit', 'driver_arrived'])
        .order_by('-leg_number', '-id')
        .first()
    )
    if open_leg:
        raise ValidationError(
            f"La guía {shipment.tracking_code} aún figura en tránsito hacia {open_leg.to_branch.name} "
            f"(Tramo #{open_leg.leg_number}). Debe ser recibida primero por el Depositario de {open_leg.to_branch.name}."
        )

    if shipment.current_branch_id and shipment.current_branch_id != from_branch.id:
        raise ValidationError(
            f"La guía {shipment.tracking_code} está en custodia de {shipment.current_branch.name}, no de {from_branch.name}."
        )
    if not shipment.current_branch_id and shipment.status not in ('created', 'assigned'):
        raise ValidationError(
            f"La guía {shipment.tracking_code} no ha sido recibida en el depósito de {from_branch.name}."
        )

    if not is_return_leg:
        allowed, err_msg = from_branch.validate_dispatch_target(to_branch)
        if not allowed:
            raise ValidationError(err_msg)

    next_leg_num = ShipmentLeg.all_objects.filter(shipment=shipment).count() + 1
    leg = ShipmentLeg.all_objects.create(
        tenant=shipment.tenant,
        shipment=shipment,
        leg_number=next_leg_num,
        from_branch=from_branch,
        to_branch=to_branch,
        driver=driver,
        vehicle=vehicle,
        dispatched_by=actor,
        dispatched_at=timezone.now(),
        dispatch_notes=(note or '').strip(),
        status='in_transit',
        condition_status='pending',
        is_return_leg=is_return_leg,
        create_by=actor,
        write_by=actor,
    )

    is_direct_to_final = (
        not is_return_leg
        and shipment.destination_branch_id
        and to_branch.id == shipment.destination_branch_id
    )
    shipment.assigned_driver = driver
    shipment.assigned_vehicle = vehicle
    shipment.current_branch = None
    shipment.target_branch = to_branch
    if is_return_leg:
        shipment.status = 'damaged_return'
    else:
        shipment.status = 'out_for_delivery' if is_direct_to_final else 'in_transit'

    if from_branch.location:
        shipment.current_location = from_branch.location

    veh_txt = f" • Vehículo {vehicle.plate}" if vehicle else ''
    if is_return_leg:
        ev_title = f"Devolución Tramo #{next_leg_num}: {from_branch.city} → {to_branch.city}"
        ev_desc = (
            f"Paquete devuelto por daño bajo custodia de {driver.display_name}{veh_txt}. "
            f"{note}".strip()
        )
    elif next_leg_num > 1:
        ev_title = f"Transbordo Tramo #{next_leg_num}: {from_branch.city} → {to_branch.city}"
        ev_desc = (
            f"Relevo despachado desde depósito de {from_branch.name} con conductor "
            f"{driver.display_name}{veh_txt}. Pendiente recepción por Depositario en {to_branch.name}. {note}".strip()
        )
    else:
        ev_title = f"Despacho Tramo #1: {from_branch.city} → {to_branch.city}"
        ev_desc = (
            f"Salida desde {from_branch.name} con conductor {driver.display_name}{veh_txt}. "
            f"Pendiente recepción por Depositario en {to_branch.name}. {note}".strip()
        )

    shipment.history_log = append_history_log(shipment.history_log, ev_title, actor)
    shipment.save()

    ShipmentPiece.all_objects.filter(
        shipment=shipment,
    ).exclude(status__in=['missing', 'damaged_rejected', 'delivered']).update(
        status='in_transit',
        current_branch=None,
    )

    if vehicle:
        vehicle.status = 'on_route'
        vehicle.save(update_fields=['status', 'write_date'])

    ShipmentEvent.all_objects.create(
        tenant=shipment.tenant,
        shipment=shipment,
        status=shipment.status,
        title=ev_title,
        description=ev_desc,
        location=from_branch.location or shipment.origin_location,
        location_label=f"{from_branch.name} ({from_branch.city})",
        create_by=actor,
    )
    return leg


@transaction.atomic
def driver_report_branch_arrival(*, shipment: Shipment, driver_user, note: str = '') -> ShipmentLeg:
    """
    Allow a driver to notify arrival at the target branch's dock.
    NEVER transfers custody or marks the package received — Depositario signature is still required.
    """
    leg = (
        ShipmentLeg.all_objects.select_related('from_branch', 'to_branch', 'driver')
        .filter(shipment=shipment, status__in=['in_transit', 'driver_arrived'])
        .order_by('-leg_number', '-id')
        .first()
    )
    if not leg:
        if shipment.target_branch or shipment.destination_branch:
            to_b = shipment.target_branch or shipment.destination_branch
            from_b = shipment.origin_branch or to_b
            leg = ShipmentLeg.all_objects.create(
                tenant=shipment.tenant,
                shipment=shipment,
                leg_number=ShipmentLeg.all_objects.filter(shipment=shipment).count() + 1,
                from_branch=from_b,
                to_branch=to_b,
                driver=shipment.assigned_driver or driver_user,
                vehicle=shipment.assigned_vehicle,
                status='in_transit',
                condition_status='pending',
            )
        else:
            raise ValidationError('Este envío no tiene un tramo activo hacia una sucursal.')

    if driver_user.role == 'driver' and leg.driver_id and leg.driver_id != driver_user.id:
        raise PermissionDenied('Este tramo está asignado a otro conductor.')

    now = timezone.now()
    leg.status = 'driver_arrived'
    leg.driver_reported_arrival_at = now
    leg.driver_arrival_notes = (note or '').strip()
    leg.write_by = driver_user
    leg.save(update_fields=['status', 'driver_reported_arrival_at', 'driver_arrival_notes', 'write_by', 'write_date'])

    if leg.to_branch and leg.to_branch.location:
        shipment.current_location = leg.to_branch.location

    ev_title = f"Conductor reportó llegada en andén de {leg.to_branch.name} (Sin recibir aún)"
    ev_desc = (
        f"El conductor {driver_user.display_name} notificó llegada en {leg.to_branch.name}. "
        f"IMPORTANTE: El paquete sigue bajo responsabilidad del conductor hasta ser revisado y recibido por el Depositario. "
        f"{note}".strip()
    )
    shipment.history_log = append_history_log(shipment.history_log, ev_title, driver_user)
    shipment.save(update_fields=['current_location', 'history_log', 'write_date'])

    ShipmentEvent.all_objects.create(
        tenant=shipment.tenant,
        shipment=shipment,
        status=shipment.status,
        title=ev_title,
        description=ev_desc,
        location=leg.to_branch.location or shipment.current_location,
        location_label=f"Andén {leg.to_branch.name} ({leg.to_branch.city})",
        create_by=driver_user,
    )
    return leg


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
            ev_title = f"Recibido y verificado en Depósito Destino: {branch.name}"
            ev_desc = (
                f"Depositario {custodian_user.display_name} recibió de {driver_lbl} (Tramo #{leg.leg_number}) "
                f"• Estado físico: {cond_txt}. Disponible para entrega en taquilla."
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


@transaction.atomic
def create_dispatch_manifest(
    *,
    from_branch: Branch,
    to_branch: Branch,
    driver,
    vehicle=None,
    shipments=None,
    actor=None,
    note: str = '',
) -> DispatchManifest:
    """
    Step 1 of Batch Relay Custody:
    Depositario (e.g. Pablo Briceño in Charallave) groups multiple client shipments into a
    DispatchManifest for `driver` (e.g. Diana Acosta) heading to `to_branch` (e.g. Caracas).
    The trip does NOT start yet (`pending_driver_check`) until `driver` physically checks
    every package inside the vehicle and confirms departure.
    """
    if not from_branch or not to_branch:
        raise ValidationError('Debes indicar la sucursal de salida y la sucursal destino del relevo.')
    if from_branch.id == to_branch.id:
        raise ValidationError('La sucursal destino del relevo debe ser distinta a la sucursal actual.')
    if not driver or getattr(driver, 'role', None) != 'driver':
        raise ValidationError('Debes asignar un Conductor responsable para armar el manifiesto de carga.')
    ship_list = list(shipments or [])
    if not ship_list:
        raise ValidationError('Debes seleccionar al menos un paquete para incluir en el manifiesto de carga.')

    allowed, err_msg = from_branch.validate_dispatch_target(to_branch)
    if not allowed:
        raise ValidationError(err_msg)

    # Pre-validate every shipment is in custody of `from_branch` and has no open leg
    for s in ship_list:
        if s.status in ('delivered', 'cancelled'):
            raise ValidationError(f"La guía {s.tracking_code} ya está {s.get_status_display()}.")
        open_leg = ShipmentLeg.all_objects.filter(
            shipment=s, status__in=['pending_driver_check', 'in_transit', 'driver_arrived']
        ).first()
        if open_leg:
            raise ValidationError(
                f"La guía {s.tracking_code} ya tiene un tramo/manifiesto activo hacia {open_leg.to_branch.name}."
            )
        if s.current_branch_id and s.current_branch_id != from_branch.id:
            raise ValidationError(
                f"La guía {s.tracking_code} está en custodia de {s.current_branch.name}, no de {from_branch.name}."
            )

    manifest = DispatchManifest.all_objects.create(
        tenant=from_branch.tenant,
        from_branch=from_branch,
        to_branch=to_branch,
        driver=driver,
        vehicle=vehicle,
        created_by=actor,
        status='pending_driver_check',
        notes=(note or '').strip(),
        create_by=actor,
        write_by=actor,
    )

    veh_txt = f" • Vehículo {vehicle.plate}" if vehicle else ''
    for s in ship_list:
        next_leg_num = ShipmentLeg.all_objects.filter(shipment=s).count() + 1
        ShipmentLeg.all_objects.create(
            tenant=s.tenant,
            shipment=s,
            manifest=manifest,
            leg_number=next_leg_num,
            from_branch=from_branch,
            to_branch=to_branch,
            driver=driver,
            vehicle=vehicle,
            dispatched_by=actor,
            dispatched_at=timezone.now(),
            dispatch_notes=(note or f"Manifiesto {manifest.code}")[:255],
            status='pending_driver_check',
            driver_loaded_confirmed=False,
            condition_status='pending',
            is_return_leg=(s.status == 'damaged_return'),
            create_by=actor,
            write_by=actor,
        )
        s.assigned_driver = driver
        s.assigned_vehicle = vehicle
        s.target_branch = to_branch
        if s.status == 'created':
            s.status = 'assigned'
        ev_title = f"Asignado a Manifiesto {manifest.code}: {from_branch.city} → {to_branch.city}"
        ev_desc = (
            f"Organizado en depósito de {from_branch.name} por {actor.display_name if actor else 'Depósito'} "
            f"para conductor {driver.display_name}{veh_txt}. Esperando revisión de carga en vehículo antes de salir."
        )
        s.history_log = append_history_log(s.history_log, ev_title, actor)
        s.save()

        ShipmentEvent.all_objects.create(
            tenant=s.tenant,
            shipment=s,
            status=s.status,
            title=ev_title,
            description=ev_desc,
            location=from_branch.location or s.origin_location,
            location_label=f"Depósito {from_branch.name} ({from_branch.city})",
            create_by=actor,
        )

    return manifest


@transaction.atomic
def driver_confirm_manifest_departure(
    *,
    manifest: DispatchManifest,
    driver_user,
    checked_leg_ids,
    note: str = '',
) -> DispatchManifest:
    """
    Step 2 of Batch Relay Custody:
    Driver (e.g. Diana Acosta / Ramón Pacheco) verifies every single package on the manifest
    is physically inside their vehicle. Only when ALL assigned packages are checked does the
    trip formally begin (`in_transit`).
    """
    if driver_user.role == 'driver' and manifest.driver_id != driver_user.id:
        raise PermissionDenied('Este manifiesto está asignado a otro conductor.')
    if manifest.status != 'pending_driver_check':
        raise ValidationError(f"El manifiesto {manifest.code} ya no está pendiente de revisión de carga.")

    legs = list(
        manifest.legs.select_related('shipment', 'from_branch', 'to_branch').order_by('id')
    )
    if not legs:
        raise ValidationError('Este manifiesto no tiene paquetes asignados.')

    expected_ids = {l.id for l in legs}
    checked_set = {int(x) for x in (checked_leg_ids or []) if str(x).isdigit()}
    missing_checks = expected_ids - checked_set
    if missing_checks:
        raise ValidationError(
            f"Debes verificar y marcar TODOS los paquetes ({len(expected_ids)}) dentro del vehículo "
            f"antes de iniciar el viaje. Faltan {len(missing_checks)} por confirmar."
        )

    now = timezone.now()
    manifest.status = 'in_transit'
    manifest.driver_confirmed_at = now
    manifest.driver_notes = (note or '').strip()
    manifest.write_by = driver_user
    manifest.save(update_fields=['status', 'driver_confirmed_at', 'driver_notes', 'write_by', 'write_date'])

    if manifest.vehicle:
        manifest.vehicle.status = 'on_route'
        manifest.vehicle.save(update_fields=['status', 'write_date'])

    veh_txt = f" ({manifest.vehicle.plate})" if manifest.vehicle else ''
    for leg in legs:
        leg.driver_loaded_confirmed = True
        leg.status = 'in_transit'
        leg.dispatched_at = now
        leg.write_by = driver_user
        leg.save(update_fields=['driver_loaded_confirmed', 'status', 'dispatched_at', 'write_by', 'write_date'])

        s = leg.shipment
        is_direct_to_final = (
            not leg.is_return_leg
            and s.destination_branch_id
            and leg.to_branch_id == s.destination_branch_id
        )
        s.current_branch = None
        s.target_branch = leg.to_branch
        s.assigned_driver = manifest.driver
        s.assigned_vehicle = manifest.vehicle
        if leg.is_return_leg:
            s.status = 'damaged_return'
        else:
            s.status = 'out_for_delivery' if is_direct_to_final else 'in_transit'

        ev_title = f"Viaje iniciado ({manifest.code}): {leg.from_branch.city} → {leg.to_branch.city}"
        ev_desc = (
            f"El conductor {driver_user.display_name}{veh_txt} confirmó que el paquete está cargado "
            f"y conforme dentro del vehículo e inició el viaje hacia {leg.to_branch.name}. {note}".strip()
        )
        s.history_log = append_history_log(s.history_log, ev_title, driver_user)
        s.save()

        ShipmentPiece.all_objects.filter(shipment=s).exclude(
            status__in=['missing', 'damaged_rejected', 'delivered']
        ).update(status='in_transit', current_branch=None)

        ShipmentEvent.all_objects.create(
            tenant=s.tenant,
            shipment=s,
            status=s.status,
            title=ev_title,
            description=ev_desc,
            location=leg.from_branch.location or s.origin_location,
            location_label=f"Salida {leg.from_branch.name} ({leg.from_branch.city})",
            create_by=driver_user,
        )

    return manifest


@transaction.atomic
def driver_report_manifest_arrival(
    *,
    manifest: DispatchManifest,
    driver_user,
    note: str = '',
) -> DispatchManifest:
    """
    Step 3 of Batch Relay Custody:
    Driver arrives at `to_branch` (e.g. Caracas) and reports delivery of the manifest cargo at the dock.
    Driver is STILL responsible until `to_branch`'s Depositario verifies & signs the manifest.
    """
    if driver_user.role == 'driver' and manifest.driver_id != driver_user.id:
        raise PermissionDenied('Este manifiesto está asignado a otro conductor.')
    if manifest.status != 'in_transit':
        raise ValidationError(f"El manifiesto {manifest.code} debe estar En Viaje para reportar llegada.")

    now = timezone.now()
    manifest.status = 'driver_arrived'
    manifest.driver_arrived_at = now
    if note:
        manifest.driver_notes = (note or '').strip()
    manifest.write_by = driver_user
    manifest.save(update_fields=['status', 'driver_arrived_at', 'driver_notes', 'write_by', 'write_date'])

    for leg in manifest.legs.select_related('shipment').filter(status='in_transit'):
        driver_report_branch_arrival(
            shipment=leg.shipment,
            driver_user=driver_user,
            note=note or f"Llegada de Manifiesto {manifest.code} al andén de {manifest.to_branch.name}.",
        )

    return manifest


@transaction.atomic
def warehouse_receive_manifest(
    *,
    manifest: DispatchManifest,
    branch: Branch,
    custodian_user,
    leg_decisions: dict,
    notes: str = '',
) -> dict:
    """
    Step 4 of Batch Relay Custody:
    Receiving Depositario (e.g. Fabiola Delgado in Caracas) verifies the entire manifest list
    sent from `from_branch` (Charallave) by `driver` (Diana Acosta).
    Once confirmed, the manifest closes (`completed` or `completed_with_issues`), releasing the
    driver from their obligation for this leg, and putting received packages in `branch` custody
    ready for the next relay leg (e.g. Fabiola -> Ramón Pacheco -> Valencia) or final counter pickup.
    """
    if not can_confirm_warehouse_custody(custodian_user):
        raise PermissionDenied('Solo un Depositario (o Gerente) puede verificar y recibir un manifiesto.')
    if manifest.to_branch_id != branch.id and not custodian_user.is_super_admin:
        raise ValidationError(f"El manifiesto {manifest.code} está dirigido a {manifest.to_branch.name}, no a {branch.name}.")
    if manifest.status not in ('in_transit', 'driver_arrived'):
        raise ValidationError(f"El manifiesto {manifest.code} no está listo para recepción (estado: {manifest.get_status_display()}).")

    legs = list(
        manifest.legs.select_related('shipment', 'from_branch', 'to_branch', 'driver')
        .filter(status__in=['in_transit', 'driver_arrived'])
        .order_by('id')
    )
    now = timezone.now()
    received_ok_count = 0
    issues_count = 0
    driver_lbl = manifest.driver.display_name if manifest.driver else 'Conductor'

    for leg in legs:
        dec = leg_decisions.get(leg.id) or leg_decisions.get(str(leg.id)) or {}
        is_received = bool(dec.get('received', True))
        cond = dec.get('condition') or 'good'
        leg_note = (dec.get('notes') or '').strip()
        piece_ids = dec.get('received_piece_ids')

        if not is_received:
            issues_count += 1
            miss_msg = (
                f"PAQUETE FALTANTE en recepción de Manifiesto {manifest.code} en {branch.name} "
                f"(Conductor: {driver_lbl}). {leg_note}".strip()
            )
            leg.status = 'received_observation'
            leg.condition_status = 'minor_issue'
            leg.received_by = custodian_user
            leg.received_at = now
            leg.inspection_notes = miss_msg
            leg.write_by = custodian_user
            leg.save()

            ShipmentPiece.all_objects.filter(shipment=leg.shipment).update(
                status='missing',
                current_branch=None,
                last_inspected_by=custodian_user,
                last_inspected_at=now,
                inspection_notes=miss_msg[:255],
            )
            s = leg.shipment
            s.history_log = append_history_log(s.history_log, miss_msg, custodian_user)
            s.save(update_fields=['history_log', 'write_date'])
            ShipmentEvent.all_objects.create(
                tenant=s.tenant,
                shipment=s,
                status=s.status,
                title=f"ALERTA FALTANTE en {branch.name} ({manifest.code})",
                description=miss_msg,
                location=branch.location or s.current_location,
                location_label=f"Depósito {branch.name} ({branch.city})",
                create_by=custodian_user,
            )
            continue

        if cond in ('minor_issue', 'damaged') and not leg_note:
            leg_note = (
                f"Novedad reportada al recibir Manifiesto {manifest.code} en {branch.name}."
            )

        res = warehouse_inspect_and_receive(
            shipment=leg.shipment,
            branch=branch,
            custodian_user=custodian_user,
            condition_status=cond,
            inspection_notes=leg_note,
            receive_mode='auto',
            received_piece_ids=piece_ids,
        )
        if cond != 'good' or (res.get('missing_pieces')):
            issues_count += 1
        else:
            received_ok_count += 1

    manifest.status = 'completed_with_issues' if issues_count > 0 else 'completed'
    manifest.received_by = custodian_user
    manifest.received_at = now
    manifest.receiving_notes = (notes or '').strip() or (
        f"Verificado por {custodian_user.display_name}: {received_ok_count} conforme(s), {issues_count} con novedad/faltante."
    )
    manifest.write_by = custodian_user
    manifest.save(update_fields=['status', 'received_by', 'received_at', 'receiving_notes', 'write_by', 'write_date'])

    if manifest.vehicle:
        manifest.vehicle.status = 'available'
        manifest.vehicle.save(update_fields=['status', 'write_date'])

    return {
        'manifest': manifest,
        'received_ok_count': received_ok_count,
        'issues_count': issues_count,
    }
