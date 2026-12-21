from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentEvent, ShipmentLeg, ShipmentPiece
from logistics.utils.audit_utils import append_history_log


from .helpers import recommend_next_hop_for_shipment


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

    ev_title = f"Conductor reportó llegada en andén de {leg.to_branch.name} — En espera de verificación de depósito"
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
