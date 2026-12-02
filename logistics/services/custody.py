from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from logistics.models import Branch, Shipment, ShipmentEvent, ShipmentLeg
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
        ShipmentLeg.all_objects.filter(shipment=shipment, status__in=['in_transit', 'driver_arrived'])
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
    return {'leg': leg, 'return_leg': None, 'action': action}
