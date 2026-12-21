from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentEvent, ShipmentLeg, ShipmentPiece
from logistics.utils.audit_utils import append_history_log


from .helpers import can_confirm_warehouse_custody


@transaction.atomic
def initialize_shipment_legs(shipment: Shipment, actor=None) -> list:
    """
    Step 0 (Pre-structure):
    Upon creating a shipment at counter, pre-generate its planned Hub & Spoke ShipmentLegs
    and set initial custody (`current_branch = origin_branch`).
    """
    existing = list(ShipmentLeg.all_objects.filter(shipment=shipment).order_by('leg_number', 'id'))
    if existing:
        return existing

    if shipment.origin_branch_id and not shipment.current_branch_id:
        shipment.current_branch = shipment.origin_branch
        shipment.save(update_fields=['current_branch', 'write_date'])

    if not shipment.origin_branch_id or not shipment.destination_branch_id:
        return []
    if shipment.origin_branch_id == shipment.destination_branch_id:
        return []

    created_legs = []
    try:
        from logistics.services.pricing import plan_multi_leg_hub_route
        plan = plan_multi_leg_hub_route(shipment.origin_branch, shipment.destination_branch)
        planned = plan.get('legs') or []
    except Exception:
        planned = []

    if not planned:
        planned = [{
            'leg_number': 1,
            'from_id': shipment.origin_branch_id,
            'to_id': shipment.destination_branch_id,
            'role_label': 'Tramo Directo a Sucursal Destino',
        }]

    for idx, rl in enumerate(planned, start=1):
        leg = ShipmentLeg.all_objects.create(
            tenant=shipment.tenant,
            shipment=shipment,
            leg_number=rl.get('leg_number') or idx,
            from_branch_id=rl['from_id'],
            to_branch_id=rl['to_id'],
            dispatch_notes=(rl.get('role_label') or '')[:255],
            status='planned',
            condition_status='pending',
            create_by=actor,
            write_by=actor,
        )
        created_legs.append(leg)
    return created_legs


@transaction.atomic
def scan_piece_for_step(
    *,
    shipment: Shipment,
    piece_code_or_id,
    action: str,
    actor,
    branch: Branch = None,
    note: str = '',
) -> dict:
    """
    Golden-Rule piece-by-piece QR scan endpoint backing Steps 2, 4, 5, 6, and 7:
    1) Validates expected shipment status for the requested action.
    2) Validates active custodian (`actor.branch == current_branch` or `to_branch` of open leg).
    3) Marks the individual ShipmentPiece and only advances / closes the leg & manifest
       when 100% of active pieces are scanned.
    """
    if not actor or not actor.is_authenticated:
        raise PermissionDenied('Autenticación requerida.')

    action = (action or '').strip().lower()
    if action not in ('load', 'receive', 'deliver'):
        raise ValidationError('Acción de escaneo inválida (usa load, receive o deliver).')

    all_pieces = list(ShipmentPiece.all_objects.filter(shipment=shipment).order_by('piece_number', 'id'))
    if not all_pieces:
        raise ValidationError('Esta guía no tiene piezas registradas para escanear.')

    target_piece = None
    raw_val = str(piece_code_or_id or '').strip()
    if raw_val.isdigit():
        target_piece = next((p for p in all_pieces if p.id == int(raw_val)), None)
    if target_piece is None and raw_val:
        target_piece = next((p for p in all_pieces if (p.piece_code or '').upper() == raw_val.upper()), None)
    if target_piece is None:
        raise ValidationError(f"La pieza '{raw_val}' no pertenece a la guía {shipment.tracking_code}.")

    now = timezone.now()
    total_count = len(all_pieces)

    if action == 'load':
        if shipment.status not in ('created', 'assigned', 'at_relay_branch'):
            raise ValidationError(
                f"Candado FSM: la guía está en estado '{shipment.get_status_display()}' y no puede cargarse en unidad."
            )
        custodian_branch = shipment.current_branch or shipment.origin_branch
        if not actor.is_super_admin:
            if actor.role not in ('warehouse', 'company_admin'):
                raise PermissionDenied('Solo personal de Depósito puede escanear carga a unidad.')
            if custodian_branch and actor.branch_id != custodian_branch.id:
                raise PermissionDenied(
                    f"Candado de Sucursal: el paquete está en custodia de {custodian_branch.name}, no de tu sucursal."
                )
        target_piece.status = 'loaded'
        target_piece.last_inspected_by = actor
        target_piece.last_inspected_at = now
        if note:
            target_piece.inspection_notes = note[:255]
        target_piece.save(update_fields=['status', 'last_inspected_by', 'last_inspected_at', 'inspection_notes', 'write_date'])
        scanned_count = sum(1 for p in all_pieces if p.status == 'loaded')
        return {
            'action': 'load',
            'piece': target_piece,
            'scanned_count': scanned_count,
            'total_count': total_count,
            'completed': scanned_count == total_count,
            'shipment_status': shipment.status,
            'message': f"Pieza {target_piece.piece_code} cargada ({scanned_count}/{total_count}).",
        }

    if action == 'receive':
        if shipment.status not in ('in_transit', 'out_for_delivery', 'assigned'):
            raise ValidationError(
                f"Candado FSM: la guía está en '{shipment.get_status_display()}' y no está en tránsito hacia recepción."
            )
        open_leg = (
            ShipmentLeg.all_objects.select_related('from_branch', 'to_branch', 'manifest', 'driver')
            .filter(shipment=shipment, status__in=['pending_driver_check', 'in_transit', 'driver_arrived'])
            .order_by('leg_number', 'id')
            .first()
        )
        target_branch = (
            (open_leg.to_branch if open_leg else None)
            or shipment.target_branch
            or branch
            or shipment.destination_branch
        )
        if not target_branch:
            raise ValidationError('No se pudo determinar la oficina receptora para este tramo.')

        if not actor.is_super_admin:
            if actor.role not in ('warehouse', 'company_admin'):
                raise PermissionDenied('Solo personal de Depósito puede recepcionar piezas entrantes.')
            if actor.branch_id != target_branch.id:
                raise PermissionDenied(
                    f"Candado de Sucursal: este tramo va dirigido a {target_branch.name}, no a tu sucursal."
                )

        is_final_dest = (shipment.destination_branch_id == target_branch.id)
        target_piece_status = 'at_destination' if is_final_dest else 'at_relay'
        target_piece.status = target_piece_status
        target_piece.current_branch = target_branch
        target_piece.last_inspected_by = actor
        target_piece.last_inspected_at = now
        target_piece.inspection_notes = (note or f"Escaneado en {target_branch.name}")[:255]
        target_piece.save(
            update_fields=[
                'status', 'current_branch', 'last_inspected_by',
                'last_inspected_at', 'inspection_notes', 'write_date',
            ]
        )

        received_count = sum(
            1 for p in all_pieces
            if p.current_branch_id == target_branch.id
            and p.status in ('at_relay', 'at_destination', 'received_ok', 'received_observation')
        )
        completed = (received_count == total_count)
        if completed:
            if open_leg:
                open_leg.status = 'received_ok'
                open_leg.condition_status = 'good'
                open_leg.received_by = actor
                open_leg.received_at = now
                open_leg.inspection_notes = note or f"Recepción 100% ({received_count}/{total_count} piezas)."
                open_leg.write_by = actor
                open_leg.save()

                if open_leg.manifest_id:
                    manifest = open_leg.manifest
                    still_open = manifest.legs.filter(
                        status__in=['pending_driver_check', 'in_transit', 'driver_arrived']
                    ).exists()
                    if not still_open:
                        manifest.status = 'completed'
                        manifest.received_by = actor
                        manifest.received_at = now
                        manifest.receiving_notes = f"Cerrado automáticamente al escanear {received_count}/{total_count} piezas."
                        manifest.write_by = actor
                        manifest.save(
                            update_fields=['status', 'received_by', 'received_at', 'receiving_notes', 'write_by', 'write_date']
                        )
                        if manifest.vehicle:
                            manifest.vehicle.status = 'available'
                            manifest.vehicle.save(update_fields=['status', 'write_date'])

            shipment.current_branch = target_branch
            shipment.target_branch = None
            if target_branch.location:
                shipment.current_location = target_branch.location
            if is_final_dest:
                shipment.status = 'at_destination_branch'
                shipment.remaining_distance_km = Decimal('0.00')
                shipment.remaining_eta_min = 0
                contact_ref = shipment.recipient_phone or shipment.recipient_email or shipment.recipient_name
                shipment.recipient_notified_at = now
                shipment.recipient_notified_by = actor
                shipment.recipient_notification_note = (
                    f"Notificación enviada a {shipment.recipient_name} ({contact_ref}) — "
                    f"Disponible para retiro en {target_branch.name} presentando C.I. y guía {shipment.tracking_code}."
                )[:255]
                ev_title = f"Recibido en oficina destino: {target_branch.name} ({received_count}/{total_count} piezas)"
                ev_desc = f"Depositario {actor.display_name} escaneó todas las piezas. Receptor notificado para retiro."
            else:
                shipment.status = 'at_relay_branch'
                ev_title = f"Recibido en centro de relevo: {target_branch.name} ({received_count}/{total_count} piezas)"
                ev_desc = f"Depositario {actor.display_name} escaneó todas las piezas. Listo para despacho del siguiente tramo."

            shipment.history_log = append_history_log(shipment.history_log, ev_title, actor)
            shipment.save()
            ShipmentEvent.all_objects.create(
                tenant=shipment.tenant,
                shipment=shipment,
                status=shipment.status,
                title=ev_title,
                description=ev_desc,
                location=target_branch.location or shipment.current_location,
                location_label=f"Depósito {target_branch.name} ({target_branch.city})",
                create_by=actor,
            )

        return {
            'action': 'receive',
            'piece': target_piece,
            'scanned_count': received_count,
            'total_count': total_count,
            'completed': completed,
            'shipment_status': shipment.status,
            'message': (
                f"Pieza {target_piece.piece_code} recibida ({received_count}/{total_count}). "
                + ("Custodia transferida completamente." if completed else "Faltan piezas por escanear.")
            ),
        }

    # action == 'deliver' (Step 7 pre-delivery scan)
    if shipment.status != 'at_destination_branch':
        raise ValidationError(
            f"Candado FSM: la guía debe estar en 'Disponible para Retiro en Oficina' para entregar al receptor."
        )
    if not actor.is_super_admin:
        if actor.role not in ('dispatcher', 'company_admin'):
            raise PermissionDenied('Solo personal de Taquilla puede procesar el retiro final.')
        if shipment.destination_branch_id and actor.branch_id != shipment.destination_branch_id:
            raise PermissionDenied('Candado de Sucursal: solo la sucursal destino puede entregar este paquete.')
    if shipment.payment_modality == 'cod' and shipment.invoices.filter(state='draft').exists():
        raise ValidationError('Candado COD: la factura de Cobro en Destino está pendiente de pago en caja.')

    target_piece.status = 'delivered'
    target_piece.current_branch = None
    target_piece.last_inspected_by = actor
    target_piece.last_inspected_at = now
    if note:
        target_piece.inspection_notes = note[:255]
    target_piece.save(
        update_fields=['status', 'current_branch', 'last_inspected_by', 'last_inspected_at', 'inspection_notes', 'write_date']
    )
    delivered_count = sum(1 for p in all_pieces if p.status == 'delivered')
    return {
        'action': 'deliver',
        'piece': target_piece,
        'scanned_count': delivered_count,
        'total_count': total_count,
        'completed': delivered_count == total_count,
        'shipment_status': shipment.status,
        'message': f"Pieza {target_piece.piece_code} validada para entrega ({delivered_count}/{total_count}).",
    }


def build_shipment_fsm_state(shipment: Shipment, user) -> dict:
    """
    Build the visual FSM workflow state & active branch lock status for `shipment_detail.html`.
    """
    pieces = list(shipment.pieces.order_by('piece_number', 'id'))
    legs = list(
        shipment.legs.select_related('from_branch', 'to_branch', 'driver', 'vehicle', 'manifest')
        .order_by('leg_number', 'id')
    )
    total_pieces = len(pieces)
    cod_blocked = (
        shipment.payment_modality == 'cod'
        and shipment.invoices.filter(state='draft').exists()
    )

    user_branch_id = getattr(user, 'branch_id', None) if user else None
    is_super = bool(user and user.is_super_admin)
    role = getattr(user, 'role', None) if user else None

    open_leg = next(
        (l for l in legs if l.status in ('pending_driver_check', 'in_transit', 'driver_arrived')),
        None,
    )
    if shipment.status == 'delivered':
        custodian_label = 'Cerrado — Entregado al Receptor'
        custodian_branch_id = None
    elif shipment.current_branch_id:
        custodian_label = f"{shipment.current_branch.name} ({shipment.current_branch.code})"
        custodian_branch_id = shipment.current_branch_id
    elif open_leg:
        drv = open_leg.driver.display_name if open_leg.driver else 'Conductor'
        custodian_label = f"En Tránsito con {drv} → {open_leg.to_branch.name}"
        custodian_branch_id = None
    else:
        custodian_label = 'En Tránsito'
        custodian_branch_id = None

    has_custom_funcs = bool(user and getattr(user, 'is_authenticated', False) and user.functionalities.exists())
    has_wh_perm = bool(
        is_super
        or (user and user.has_functionality('operate_warehouse'))
        or (not has_custom_funcs and role in ('warehouse', 'company_admin'))
    )
    has_counter_perm = bool(
        is_super
        or (user and user.has_functionality('operate_branch'))
        or (not has_custom_funcs and role in ('dispatcher', 'company_admin'))
    )

    can_load = (
        shipment.status in ('created', 'assigned', 'at_relay_branch')
        and (is_super or (has_wh_perm and user_branch_id == custodian_branch_id))
    )
    can_receive = (
        shipment.status in ('in_transit', 'out_for_delivery', 'assigned')
        and open_leg is not None
        and (is_super or (has_wh_perm and user_branch_id == open_leg.to_branch_id))
    )
    can_deliver = (
        shipment.status == 'at_destination_branch'
        and not cod_blocked
        and (is_super or (has_counter_perm and user_branch_id == shipment.destination_branch_id))
    )

    # Build stage cards (Origen -> Relevo(s) -> Destino)
    stages = []
    origin_b = shipment.origin_branch
    dest_b = shipment.destination_branch
    relay_branches = []
    for l in legs:
        if dest_b and l.to_branch_id != dest_b.id and l.to_branch not in relay_branches:
            relay_branches.append(l.to_branch)

    def _stage_state(branch_obj, kind):
        if not branch_obj:
            return {'state': 'locked', 'badge': 'Bloqueado'}
        if shipment.status == 'delivered':
            return {'state': 'done', 'badge': 'Completado'}
        if kind == 'origin':
            if shipment.current_branch_id == branch_obj.id and shipment.status in ('created', 'assigned'):
                return {'state': 'active', 'badge': 'Custodia Activa'}
            return {'state': 'done', 'badge': 'Despachado'}
        if kind == 'relay':
            if shipment.current_branch_id == branch_obj.id and shipment.status == 'at_relay_branch':
                return {'state': 'active', 'badge': 'Custodia Activa (Relevo)'}
            if open_leg and open_leg.to_branch_id == branch_obj.id:
                return {'state': 'incoming', 'badge': 'Esperando Recepción'}
            if any(l.from_branch_id == branch_obj.id and l.status == 'received_ok' for l in legs):
                return {'state': 'done', 'badge': 'Relevo Completado'}
            if shipment.status == 'at_destination_branch':
                return {'state': 'done', 'badge': 'Relevo Completado'}
            return {'state': 'locked', 'badge': 'Candado Activo'}
        # destination
        if shipment.status == 'at_destination_branch':
            return {'state': 'active', 'badge': 'Disponible para Retiro'}
        if open_leg and open_leg.to_branch_id == branch_obj.id:
            return {'state': 'incoming', 'badge': 'Esperando Recepción'}
        return {'state': 'locked', 'badge': 'Candado Activo'}

    if origin_b:
        st = _stage_state(origin_b, 'origin')
        stages.append({
            'title': f"Etapa 1: {origin_b.name} (Origen)",
            'code': origin_b.code,
            'kind': 'origin',
            'state': st['state'],
            'badge': st['badge'],
            'is_user_branch': bool(is_super or user_branch_id == origin_b.id),
        })
    for idx, rb in enumerate(relay_branches, start=2):
        st = _stage_state(rb, 'relay')
        stages.append({
            'title': f"Etapa {idx}: {rb.name} (Relevo)",
            'code': rb.code,
            'kind': 'relay',
            'state': st['state'],
            'badge': st['badge'],
            'is_user_branch': bool(is_super or user_branch_id == rb.id),
        })
    if dest_b:
        st = _stage_state(dest_b, 'destination')
        stages.append({
            'title': f"Etapa {len(stages) + 1}: {dest_b.name} (Destino)",
            'code': dest_b.code,
            'kind': 'destination',
            'state': st['state'],
            'badge': st['badge'],
            'is_user_branch': bool(is_super or user_branch_id == dest_b.id),
        })

    scan_action = 'load' if can_load else ('receive' if can_receive else ('deliver' if can_deliver else None))
    if scan_action == 'load':
        scanned_count = sum(1 for p in pieces if p.status == 'loaded')
    elif scan_action == 'receive' and open_leg:
        target_st = 'at_destination' if open_leg.to_branch_id == shipment.destination_branch_id else 'at_relay'
        scanned_count = sum(1 for p in pieces if p.current_branch_id == open_leg.to_branch_id and p.status == target_st)
    elif scan_action == 'deliver':
        scanned_count = sum(1 for p in pieces if p.status == 'delivered')
    else:
        scanned_count = 0

    return {
        'stages': stages,
        'custodian_label': custodian_label,
        'custodian_branch_id': custodian_branch_id,
        'can_load': can_load,
        'can_receive': can_receive,
        'can_deliver': can_deliver,
        'cod_blocked': cod_blocked,
        'scan_action': scan_action,
        'scanned_count': scanned_count,
        'total_pieces': total_pieces,
        'open_leg': open_leg,
    }
