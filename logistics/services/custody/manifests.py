from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentEvent, ShipmentLeg, ShipmentPiece
from logistics.utils.audit_utils import append_history_log


from .dispatch import driver_report_branch_arrival
from .helpers import can_confirm_warehouse_custody, recommend_next_hop_for_shipment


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
    depart_immediately: bool = False,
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

    # Pre-validate every shipment is in custody of `from_branch`, has no open leg,
    # has no uncompleted previous legs, and has 100% of its pieces scanned as 'loaded'.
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
        planned_leg = (
            ShipmentLeg.all_objects.filter(
                shipment=s, from_branch=from_branch, to_branch=to_branch, status='planned'
            )
            .order_by('leg_number', 'id')
            .first()
        )
        if planned_leg and ShipmentLeg.all_objects.filter(
            shipment=s, leg_number__lt=planned_leg.leg_number
        ).exclude(status='received_ok').exists():
            raise ValidationError(
                f"Candado de Secuencia: la guía {s.tracking_code} tiene tramos previos sin completar antes del Tramo #{planned_leg.leg_number}."
            )
        active_pieces = list(
            ShipmentPiece.all_objects.filter(shipment=s).exclude(status__in=['missing', 'damaged_rejected', 'delivered'])
        )
        if len(active_pieces) > 1:
            unloaded = [p.piece_code for p in active_pieces if p.status != 'loaded']
            if unloaded:
                raise ValidationError(
                    f"Candado de Carga (100% piezas): debes escanear todas las piezas de {s.tracking_code} "
                    f"antes de cerrar el manifiesto. Faltan: {', '.join(unloaded)}."
                )
        elif len(active_pieces) == 1 and active_pieces[0].status != 'loaded':
            ShipmentPiece.all_objects.filter(pk=active_pieces[0].pk).update(status='loaded')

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
        planned_leg = (
            ShipmentLeg.all_objects.filter(
                shipment=s, from_branch=from_branch, to_branch=to_branch, status='planned'
            )
            .order_by('leg_number', 'id')
            .first()
        )
        if planned_leg:
            planned_leg.manifest = manifest
            planned_leg.driver = driver
            planned_leg.vehicle = vehicle
            planned_leg.dispatched_by = actor
            planned_leg.dispatched_at = timezone.now()
            planned_leg.dispatch_notes = (note or f"Manifiesto {manifest.code}")[:255]
            planned_leg.status = 'pending_driver_check'
            planned_leg.driver_loaded_confirmed = False
            planned_leg.condition_status = 'pending'
            planned_leg.is_return_leg = (s.status == 'damaged_return')
            planned_leg.write_by = actor
            planned_leg.save()
        else:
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
        ShipmentPiece.all_objects.filter(shipment=s).exclude(
            status__in=['missing', 'damaged_rejected', 'delivered']
        ).update(status='loaded', last_inspected_by=actor, last_inspected_at=timezone.now())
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

    if depart_immediately:
        leg_ids = list(manifest.legs.values_list('id', flat=True))
        driver_confirm_manifest_departure(
            manifest=manifest,
            driver_user=driver,
            checked_leg_ids=leg_ids,
            note=note or 'Despacho y salida directa desde depósito.',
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
    if manifest.status not in ('pending_driver_check', 'in_transit', 'driver_arrived'):
        raise ValidationError(f"El manifiesto {manifest.code} no está listo para recepción (estado: {manifest.get_status_display()}).")

    now = timezone.now()
    if not manifest.driver_arrived_at:
        manifest.driver_arrived_at = now
        manifest.save(update_fields=['driver_arrived_at', 'write_date'])

    legs = list(
        manifest.legs.select_related('shipment', 'from_branch', 'to_branch', 'driver')
        .filter(status__in=['pending_driver_check', 'in_transit', 'driver_arrived'])
        .order_by('id')
    )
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

    # Close any matching RouteStop / DeliveryRoute for the received legs
    from logistics.models import DeliveryRoute, RouteStop
    ship_ids = [l.shipment_id for l in legs]
    RouteStop.all_objects.filter(
        shipment_id__in=ship_ids,
        target_branch=branch,
        completed=False,
    ).update(completed=True, completed_at=now)
    if manifest.driver_id:
        for rt in DeliveryRoute.all_objects.filter(driver_id=manifest.driver_id, status__in=['planned', 'optimized', 'in_progress']):
            if not rt.stops.filter(completed=False).exists():
                rt.status = 'completed'
                rt.save(update_fields=['status', 'write_date'])

    return {
        'manifest': manifest,
        'received_ok_count': received_ok_count,
        'issues_count': issues_count,
    }
