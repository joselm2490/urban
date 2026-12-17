from datetime import timedelta
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.forms import BranchForm
from logistics.models import Branch, DeliveryRoute, Invoice, Shipment, ShipmentEvent, User, Vehicle
from logistics.services.pricing import find_nearest_branch
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2


def _is_branch_restricted_employee(user) -> bool:
    """True when a non-superadmin user (Gerente or Taquilla) is bound to a specific branch."""
    return bool(
        user
        and user.is_authenticated
        and not user.is_super_admin
        and user.role in ('company_admin', 'dispatcher')
        and user.branch_id
    )


def _enforce_branch_access(request, branch):
    """Ensure a branch-bound dispatcher can only operate inside their own assigned branch."""
    if _is_branch_restricted_employee(request.user) and request.user.branch_id != branch.id:
        messages.warning(
            request,
            f"Tu cuenta pertenece a {request.user.branch.name}. Solo puedes operar en tu sucursal asignada.",
        )
        return redirect('logistics:branch_portal', pk=request.user.branch_id)
    return None


@login_required
@tenant_required
@requires_functionality('operate_branch')
def my_branch_redirect_view(request):
    """Redirect operator/admin to their assigned branch system, or the first active branch."""
    if request.user.branch_id:
        branch = Branch.objects.filter(pk=request.user.branch_id, active=True).first()
        if branch:
            return redirect('logistics:branch_portal', pk=branch.pk)
    first_branch = Branch.objects.filter(active=True).order_by('-is_hub', 'id').first()
    if first_branch:
        return redirect('logistics:branch_portal', pk=first_branch.pk)
    messages.warning(request, 'No hay sucursales activas configuradas aún.')
    return redirect('logistics:dashboard')


@login_required
@tenant_required
@requires_functionality('operate_branch')
def branch_portal_view(request, pk):
    """
    Dedicated per-branch operational system:
    - Paquetes Recibidos (Destino Final: disponibles para retiro, en camino, entregados)
    - Paquetes Recibidos Temporal (Relevo / Transbordo en custodia)
    - Paquetes Enviados (originados en esta sucursal)
    - Empleados y Conductores propios de la sucursal (User.branch == branch)
    - Vehículos propios de la sucursal (Vehicle.home_branch == branch)
    """
    branch = Branch.objects.select_related('parent_hub').filter(pk=pk).first()
    if not branch:
        messages.warning(request, 'La sucursal solicitada ya no existe; mostrando el panel principal.')
        return redirect('logistics:dashboard')
    denied = _enforce_branch_access(request, branch)
    if denied:
        return denied

    can_switch_branches = bool(request.user.is_super_admin or not request.user.branch_id)
    all_branches = list(
        Branch.objects.select_related('parent_hub')
        .filter(active=True)
        .order_by('-is_hub', 'branch_level', 'region', 'city', 'name')
    )
    other_branches = [b for b in all_branches if b.id != branch.id]
    child_branches = [b for b in all_branches if b.parent_hub_id == branch.id]
    can_view_finance = bool(request.user.is_super_admin or request.user.has_functionality('view_invoices'))
    can_operate_warehouse = bool(request.user.is_super_admin or request.user.has_functionality('operate_warehouse'))
    can_deliver_counter = bool(request.user.is_super_admin or request.user.has_functionality('operate_branch'))
    can_dispatch_routes = bool(
        request.user.is_super_admin
        or can_operate_warehouse
        or request.user.has_functionality('optimize_routes')
    )
    active_tab = request.GET.get('tab', 'received').strip() or 'received'
    if active_tab == 'relay' and not can_operate_warehouse:
        active_tab = 'received'

    base_qs = Shipment.objects.select_related(
        'origin_branch', 'destination_branch', 'destination_branch__parent_hub',
        'current_branch', 'assigned_driver', 'assigned_vehicle',
    ).prefetch_related('invoices', 'pieces')

    # 1. Paquetes Recibidos (Destino Final = esta sucursal)
    received_shipments = list(
        base_qs.filter(destination_branch=branch).order_by('-write_date')
    )
    ready_pickup_count = sum(1 for s in received_shipments if s.status == 'at_destination_branch')
    incoming_dest_count = sum(
        1 for s in received_shipments
        if s.status in ('created', 'assigned', 'in_transit', 'at_relay_branch', 'out_for_delivery')
    )
    delivered_dest_count = sum(1 for s in received_shipments if s.status == 'delivered')

    # 2. Paquetes Recibidos Temporal (Relevo / Transbordo en esta sucursal)
    relay_shipments = list(
        base_qs.filter(current_branch=branch)
        .filter(
            Q(status='at_relay_branch')
            | (~Q(destination_branch=branch) & ~Q(origin_branch=branch))
        )
        .exclude(status__in=['delivered', 'cancelled'])
        .order_by('-write_date')
    )

    # 3. Paquetes Enviados (Originados desde esta sucursal)
    sent_shipments = list(
        base_qs.filter(origin_branch=branch).order_by('-create_date')
    )
    sent_pending_dispatch = sum(
        1 for s in sent_shipments if s.status in ('created', 'assigned')
    )

    # Financial KPIs (Money: Paid vs Pending COD for this branch)
    inv_qs = Invoice.objects.filter(
        Q(branch=branch) | Q(shipment__origin_branch=branch) | Q(shipment__destination_branch=branch)
    ).exclude(state='cancel').distinct()
    paid_agg = inv_qs.filter(state='paid').aggregate(usd=Sum('total_usd'), bs=Sum('total_bs'))
    pending_agg = inv_qs.filter(state='draft').aggregate(usd=Sum('total_usd'), bs=Sum('total_bs'))
    branch_paid_usd = paid_agg['usd'] or Decimal('0.00')
    branch_paid_bs = paid_agg['bs'] or Decimal('0.00')
    branch_pending_usd = pending_agg['usd'] or Decimal('0.00')
    branch_pending_bs = pending_agg['bs'] or Decimal('0.00')
    branch_pending_invoices_count = inv_qs.filter(state='draft').count()
    total_invoices_count = inv_qs.count()
    branch_shipments_count = base_qs.filter(Q(origin_branch=branch) | Q(destination_branch=branch)).count()

    today = timezone.localdate()
    today_paid_bs = (
        inv_qs.filter(state='paid', create_date__date=today).aggregate(bs=Sum('total_bs'))['bs']
        or Decimal('0.00')
    )
    week_start = today - timedelta(days=6)
    daily_map = {
        row['day']: (row['bs'] or Decimal('0.00'))
        for row in (
            inv_qs.filter(state='paid', create_date__date__gte=week_start)
            .annotate(day=TruncDate('create_date'))
            .values('day')
            .annotate(bs=Sum('total_bs'))
        )
    }
    weekday_names = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']
    raw_days = [
        (week_start + timedelta(days=i), daily_map.get(week_start + timedelta(days=i), Decimal('0.00')))
        for i in range(7)
    ]
    max_day_bs = max((amt for _, amt in raw_days), default=Decimal('0.00'))
    weekly_total_bs = sum((amt for _, amt in raw_days), Decimal('0.00'))
    weekly_bars = []
    for d, amt in raw_days:
        pct = max(12, int((amt / max_day_bs) * 100)) if (max_day_bs > 0 and amt > 0) else 6
        weekly_bars.append({
            'label': weekday_names[d.weekday()],
            'amount_bs': amt,
            'height_pct': pct,
            'is_today': d == today,
        })

    recent_invoices = list(inv_qs.select_related('shipment').order_by('-create_date')[:5])

    # 4. Todos los Empleados asociados a esta sucursal (Operadores, Conductores, Encargados)
    branch_employees = list(
        User.objects.filter(tenant=request.tenant, branch=branch, is_active=True)
        .annotate(
            active_shipments_count=Count(
                'assigned_shipments',
                filter=Q(assigned_shipments__status__in=['assigned', 'in_transit', 'out_for_delivery']),
            )
        )
        .order_by('role', 'first_name', 'username')
    )
    branch_drivers = [u for u in branch_employees if u.role == 'driver']
    branch_dispatchers_count = sum(1 for u in branch_employees if u.role != 'driver')

    # 5. Vehículos de esta sucursal
    branch_vehicles = list(
        Vehicle.objects.select_related('assigned_driver')
        .filter(home_branch=branch, active=True)
        .order_by('plate')
    )

    # 6. Rutas originadas en esta sucursal
    branch_routes = list(
        DeliveryRoute.objects.select_related('driver', 'vehicle')
        .filter(origin_branch=branch)
        .order_by('-route_date', '-id')[:6]
    )

    # Only suggest incoming shipments destined to THIS branch in the quick datalist (never leak other branches' private packages)
    receivable_shipments = list(
        base_qs.filter(destination_branch=branch)
        .exclude(status__in=['at_destination_branch', 'delivered', 'cancelled'])
        .order_by('-write_date')[:30]
    )

    # Attach Hub & Spoke recommended next hop & explanation to sent and relay shipments
    for s in relay_shipments:
        eval_info = branch.evaluate_hub_and_spoke_route(s.destination_branch)
        s.recommended_next_hop = eval_info['next_hop']
        s.routing_reason = eval_info['reason']
    for s in sent_shipments:
        eval_info = branch.evaluate_hub_and_spoke_route(s.destination_branch)
        s.recommended_next_hop = eval_info['next_hop']
        s.routing_reason = eval_info['reason']

    return render(request, 'branches/branch_portal.html', {
        'branch': branch,
        'child_branches': child_branches,
        'can_switch_branches': can_switch_branches,
        'all_branches': all_branches,
        'other_branches': other_branches,
        'active_tab': active_tab,
        'can_view_finance': can_view_finance,
        'can_operate_warehouse': can_operate_warehouse,
        'can_deliver_counter': can_deliver_counter,
        'can_dispatch_routes': can_dispatch_routes,
        'received_shipments': received_shipments,
        'delivered_shipments': [s for s in received_shipments if s.status == 'delivered'],
        'ready_pickup_count': ready_pickup_count,
        'incoming_dest_count': incoming_dest_count,
        'delivered_dest_count': delivered_dest_count,
        'relay_shipments': relay_shipments,
        'sent_shipments': sent_shipments,
        'sent_pending_dispatch': sent_pending_dispatch,
        'branch_employees': branch_employees,
        'branch_drivers': branch_drivers,
        'branch_dispatchers_count': branch_dispatchers_count,
        'branch_vehicles': branch_vehicles,
        'branch_routes': branch_routes,
        'receivable_shipments': receivable_shipments,
        'vehicle_type_choices': Vehicle.VEHICLE_TYPE_CHOICES,
        'branch_paid_usd': branch_paid_usd,
        'branch_paid_bs': branch_paid_bs,
        'branch_pending_usd': branch_pending_usd,
        'branch_pending_bs': branch_pending_bs,
        'branch_pending_invoices_count': branch_pending_invoices_count,
        'today_paid_bs': today_paid_bs,
        'total_invoices_count': total_invoices_count,
        'branch_shipments_count': branch_shipments_count,
        'weekly_bars': weekly_bars,
        'weekly_total_bs': weekly_total_bs,
        'recent_invoices': recent_invoices,
    })


@login_required
@tenant_required
@requires_functionality('view_branch_hierarchies')
def branch_hierarchies_view(request):
    """
    Configure the 3-tier Hub & Spoke office hierarchy (SuperAdmin by default, or users explicitly granted view_branch_hierarchies):
    Oficina Principal -> Oficina Estadal / Centro de Acopio (multiple allowed per state) -> Sucursal Hija.
    """
    if request.method == 'POST':
        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        branch_id = request.POST.get('branch_id')
        new_level = (request.POST.get('branch_level') or '').strip()
        parent_id = (request.POST.get('parent_hub_id') or '').strip()

        target = get_object_or_404(Branch, pk=branch_id)
        if new_level not in ('principal', 'primary', 'secondary'):
            msg = 'Nivel jerárquico inválido.'
            if is_ajax:
                return JsonResponse({'success': False, 'error': msg}, status=400)
            messages.error(request, msg)
            return redirect('logistics:branch_hierarchies')

        parent_obj = None
        if parent_id.isdigit():
            parent_obj = Branch.objects.filter(pk=int(parent_id), active=True).first()
            if parent_obj and parent_obj.id == target.id:
                msg = 'Una oficina no puede ser su propio centro de acopio padre.'
                if is_ajax:
                    return JsonResponse({'success': False, 'error': msg}, status=400)
                messages.error(request, msg)
                return redirect('logistics:branch_hierarchies')
            if parent_obj and parent_obj.branch_level == 'secondary':
                msg = 'El padre debe ser una Oficina Principal o un Centro de Acopio.'
                if is_ajax:
                    return JsonResponse({'success': False, 'error': msg}, status=400)
                messages.error(request, msg)
                return redirect('logistics:branch_hierarchies')

        if new_level == 'principal':
            target.branch_level = 'principal'
            target.is_hub = True
            target.is_collection_center = True
            target.parent_hub = None
        elif new_level == 'primary':
            target.branch_level = 'primary'
            target.is_hub = True
            target.is_collection_center = True
            target.parent_hub = parent_obj
        else:
            target.branch_level = 'secondary'
            target.is_hub = False
            target.is_collection_center = False
            target.parent_hub = parent_obj

        target.save()
        ok_msg = (
            f"Jerarquía de '{target.name}' actualizada: {target.get_branch_level_display()}"
            + (f" (Hija de {target.parent_hub.name})" if target.parent_hub else "")
            + "."
        )
        if is_ajax:
            return JsonResponse({'success': True, 'message': ok_msg})
        messages.success(request, ok_msg)
        return redirect('logistics:branch_hierarchies')

    all_branches = list(
        Branch.objects.select_related('parent_hub')
        .filter(active=True)
        .order_by('branch_level', 'state', 'city', 'name')
    )
    children_map = {}
    for b in all_branches:
        if b.parent_hub_id:
            children_map.setdefault(b.parent_hub_id, []).append(b)

    for b in all_branches:
        b.direct_children = children_map.get(b.id, [])

    principal_branches = [b for b in all_branches if b.branch_level == 'principal']
    acopio_branches = [b for b in all_branches if b.branch_level == 'primary']
    secondary_branches = [b for b in all_branches if b.branch_level == 'secondary']
    parent_candidates = [b for b in all_branches if b.branch_level in ('principal', 'primary')]

    return render(request, 'branches/branch_hierarchies.html', {
        'all_branches': all_branches,
        'principal_branches': principal_branches,
        'acopio_branches': acopio_branches,
        'secondary_branches': secondary_branches,
        'parent_candidates': parent_candidates,
    })


@login_required
@tenant_required
@requires_functionality('operate_branch')
def branch_receive_shipment_view(request, pk):
    """Register incoming arrival of a shipment at `branch` (either as final destination or temporary relay)."""
    branch = get_object_or_404(Branch, pk=pk)
    denied = _enforce_branch_access(request, branch)
    if denied:
        return denied
    if request.method != 'POST':
        return redirect('logistics:branch_portal', pk=branch.pk)

    tracking_code = (request.POST.get('tracking_code') or '').strip().upper()
    receive_mode = (request.POST.get('receive_mode') or 'auto').strip()
    note = (request.POST.get('note') or '').strip()

    shipment = Shipment.objects.select_related('origin_branch', 'destination_branch').filter(
        tracking_code__iexact=tracking_code
    ).first()
    if not shipment:
        messages.error(request, f"No se encontró la guía '{tracking_code}' en esta empresa.")
        return redirect('logistics:branch_portal', pk=branch.pk)

    if shipment.status in ('delivered', 'cancelled'):
        messages.warning(request, f"La guía {shipment.tracking_code} ya se encuentra {shipment.get_status_display()}.")
        return redirect('logistics:branch_portal', pk=branch.pk)

    is_final_dest = (
        receive_mode == 'final'
        or (receive_mode == 'auto' and shipment.destination_branch_id == branch.id)
    )

    with transaction.atomic():
        shipment.current_branch = branch
        if branch.location:
            shipment.current_location = branch.location

        if is_final_dest:
            shipment.status = 'at_destination_branch'
            shipment.remaining_distance_km = Decimal('0.00')
            shipment.remaining_eta_min = 0
            contact_ref = shipment.recipient_phone or shipment.recipient_email or shipment.recipient_name
            shipment.recipient_notified_at = timezone.now()
            shipment.recipient_notified_by = request.user
            shipment.recipient_notification_note = (
                f"Notificación enviada a {shipment.recipient_name} ({contact_ref}) — "
                f"Disponible para retiro en {branch.name} presentando C.I. y guía {shipment.tracking_code}."
            )[:255]
            ev_title = f"Recibido en oficina destino: {branch.name}"
            ev_desc = note or f"Paquete disponible para retiro en taquilla de {branch.name} ({branch.city}). Receptor notificado."
            tab = 'received'
            ok_msg = f"Guía {shipment.tracking_code} recibida en {branch.name} — Receptor notificado para retiro en taquilla."
        else:
            shipment.status = 'at_relay_branch'
            dest_lbl = shipment.destination_branch.name if shipment.destination_branch else shipment.destination_address
            ev_title = f"Recepción temporal (Relevo) en {branch.name}"
            ev_desc = note or f"Paquete en custodia temporal en {branch.name} ({branch.city}) esperando relevo hacia {dest_lbl}."
            tab = 'relay'
            ok_msg = f"Guía {shipment.tracking_code} ingresada como Relevo Temporal en {branch.name}."

        shipment.history_log = append_history_log(shipment.history_log, ev_title, request.user)
        shipment.save()

        ShipmentEvent.objects.create(
            tenant=request.tenant,
            shipment=shipment,
            status=shipment.status,
            title=ev_title,
            description=ev_desc,
            location=branch.location or shipment.current_location or shipment.origin_location,
            location_label=f"{branch.name} ({branch.city})",
            create_by=request.user,
        )

    messages.success(request, ok_msg)
    return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab={tab}")


@login_required
@tenant_required
@requires_functionality('operate_branch')
def branch_dispatch_shipment_view(request, pk, shipment_pk):
    """Dispatch a sent or temporary-relay package from `branch` using one of this branch's drivers & vehicles."""
    branch = get_object_or_404(Branch, pk=pk)
    denied = _enforce_branch_access(request, branch)
    if denied:
        return denied
    shipment = get_object_or_404(Shipment, pk=shipment_pk)
    if request.method != 'POST':
        return redirect('logistics:branch_portal', pk=branch.pk)

    driver_id = (request.POST.get('driver_id') or '').strip()
    vehicle_id = (request.POST.get('vehicle_id') or '').strip()
    next_branch_id = (request.POST.get('next_branch_id') or '').strip()
    note = (request.POST.get('note') or '').strip()

    driver = (
        User.objects.filter(pk=int(driver_id), tenant=request.tenant, role='driver', branch=branch).first()
        if driver_id.isdigit()
        else None
    )
    vehicle = (
        Vehicle.objects.filter(pk=int(vehicle_id), home_branch=branch).first()
        if vehicle_id.isdigit()
        else None
    )
    next_branch = (
        Branch.objects.filter(pk=int(next_branch_id), active=True).first()
        if next_branch_id.isdigit()
        else None
    )

    is_direct_to_dest = (
        next_branch is None
        or (shipment.destination_branch_id and next_branch.id == shipment.destination_branch_id)
    )
    effective_target = shipment.destination_branch if (is_direct_to_dest and shipment.destination_branch) else next_branch
    if effective_target:
        allowed, err_msg = branch.validate_dispatch_target(effective_target)
        if not allowed:
            messages.error(request, err_msg)
            tab = request.POST.get('return_tab') or 'sent'
            return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab={tab}")

    target_label = (
        shipment.destination_branch.name
        if (is_direct_to_dest and shipment.destination_branch)
        else (next_branch.name if next_branch else shipment.destination_address)
    )

    with transaction.atomic():
        shipment.assigned_driver = driver or shipment.assigned_driver
        shipment.assigned_vehicle = vehicle or shipment.assigned_vehicle
        shipment.current_branch = None
        shipment.status = 'out_for_delivery' if is_direct_to_dest else 'in_transit'
        if branch.location:
            shipment.current_location = branch.location
        ev_title = (
            f"Despachado desde {branch.name} hacia destino ({target_label})"
            if is_direct_to_dest
            else f"Relevo despachado desde {branch.name} hacia {target_label}"
        )
        driver_txt = driver.display_name if driver else 'conductor de sucursal'
        veh_txt = f" • Vehículo {vehicle.plate}" if vehicle else ''
        ev_desc = note or f"Unidad a cargo de {driver_txt}{veh_txt}."
        shipment.history_log = append_history_log(shipment.history_log, ev_title, request.user)
        shipment.save()

        if vehicle:
            vehicle.status = 'on_route'
            vehicle.save(update_fields=['status', 'write_date'])

        ShipmentEvent.objects.create(
            tenant=request.tenant,
            shipment=shipment,
            status=shipment.status,
            title=ev_title,
            description=ev_desc,
            location=branch.location or shipment.origin_location,
            location_label=f"{branch.name} ({branch.city})",
            create_by=request.user,
        )

    messages.success(request, f"Guía {shipment.tracking_code} despachada desde {branch.name} hacia {target_label}.")
    tab = request.POST.get('return_tab') or 'sent'
    return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab={tab}")


@login_required
@tenant_required
@requires_functionality('operate_branch')
def branch_deliver_shipment_view(request, pk, shipment_pk):
    """Mark a package received at `branch` as picked up / delivered to the recipient at counter."""
    branch = get_object_or_404(Branch, pk=pk)
    denied = _enforce_branch_access(request, branch)
    if denied:
        return denied
    shipment = get_object_or_404(Shipment, pk=shipment_pk, destination_branch=branch)
    if request.method != 'POST':
        return redirect('logistics:branch_portal', pk=branch.pk)

    received_by = (request.POST.get('received_by_name') or '').strip()
    third_party_pickup = request.POST.get('third_party_pickup') == '1'
    auth_doc_prefix = (request.POST.get('authorized_person_doc_prefix') or 'V').strip().upper()
    auth_doc_number = (request.POST.get('authorized_person_doc_number') or '').strip()
    auth_doc = (request.POST.get('authorized_person_document') or '').strip().upper()
    if not auth_doc and auth_doc_number:
        clean_num = ''.join(ch for ch in auth_doc_number if ch.isdigit())[:9]
        if auth_doc_prefix not in ('V', 'E'):
            auth_doc_prefix = 'V'
        auth_doc = f"{auth_doc_prefix}-{clean_num}" if clean_num else ''
    auth_photo = request.FILES.get('authorization_photo')
    verify_code = (request.POST.get('verify_tracking_code') or '').strip().upper()
    verify_doc = (request.POST.get('verify_recipient_document') or '').strip()
    note = (request.POST.get('note') or '').strip()
    next_url = (request.POST.get('next') or '').strip()
    redirect_target = next_url if next_url.startswith('/') else f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=received"

    if not third_party_pickup:
        received_by = shipment.recipient_name
    elif not received_by:
        messages.error(request, 'Debes ingresar el nombre completo del tercero autorizado que retira.')
        return redirect(redirect_target)

    if third_party_pickup:
        import re as _re
        if not auth_doc or not _re.fullmatch(r'[VE]-?\d{6,9}', auth_doc):
            messages.error(request, 'La cédula del tercero autorizado debe ser V o E con entre 6 y 9 dígitos numéricos.')
            return redirect(redirect_target)
        if '-' not in auth_doc:
            auth_doc = f"{auth_doc[0]}-{auth_doc[1:]}"
        if not auth_photo:
            messages.error(
                request,
                'Para retiro por tercero autorizado es obligatorio adjuntar la foto de la autorización junto con la fotocopia de la cédula del titular.',
            )
            return redirect(redirect_target)

    if shipment.status != 'at_destination_branch':
        messages.error(request, f"La guía {shipment.tracking_code} debe estar recibida en oficina destino antes de entregarse al receptor.")
        return redirect(redirect_target)

    if shipment.payment_modality == 'cod' and shipment.invoices.filter(state='draft').exists():
        messages.error(
            request,
            f"Candado COD: la guía {shipment.tracking_code} tiene una factura pendiente de pago en caja. Registra el cobro en Bs. o USD antes de entregar.",
        )
        return redirect(redirect_target)

    confirmed_piece_ids = {
        int(pid) for pid in request.POST.getlist('piece_ids') if str(pid).strip().isdigit()
    }
    pending_pieces_qs = shipment.pieces.exclude(status__in=['missing', 'damaged_rejected', 'delivered'])
    pending_pieces = [
        p.piece_code for p in pending_pieces_qs if p.id not in confirmed_piece_ids
    ]
    if pending_pieces:
        messages.error(
            request,
            f"Candado de Piezas: debes confirmar/escanear todas las piezas ({', '.join(pending_pieces)}) en taquilla antes de confirmar la entrega final.",
        )
        return redirect(redirect_target)

    if verify_code != shipment.tracking_code.strip().upper():
        messages.error(
            request,
            f"El número de guía/orden ingresado ({verify_code or 'vacío'}) no coincide con {shipment.tracking_code}.",
        )
        return redirect(redirect_target)

    def _norm_doc(val):
        return ''.join(ch for ch in (val or '').upper() if ch.isalnum())

    expected_doc = _norm_doc(shipment.recipient_document)
    provided_doc = _norm_doc(verify_doc)
    if expected_doc and provided_doc != expected_doc:
        messages.error(
            request,
            f"La identificación del receptor no coincide con el documento registrado ({shipment.recipient_document}).",
        )
        return redirect(redirect_target)

    with transaction.atomic():
        shipment.status = 'delivered'
        shipment.current_branch = None
        shipment.assigned_vehicle = None
        shipment.delivered_at = timezone.now()
        shipment.delivered_by = request.user
        shipment.received_by_name = received_by
        shipment.third_party_pickup = third_party_pickup
        shipment.authorized_person_document = auth_doc if third_party_pickup else ''
        if third_party_pickup and auth_photo:
            shipment.authorization_photo = auth_photo
        pickup_detail = (
            f"Retirado en taquilla de {branch.name} por tercero autorizado: {received_by} (C.I.: {auth_doc}) "
            f"con autorización y fotocopia de cédula de {shipment.recipient_name}."
            if third_party_pickup
            else f"Retirado en taquilla de {branch.name} por titular {received_by}."
        )
        shipment.delivery_notes = f"{pickup_detail} {note}".strip()
        shipment.remaining_distance_km = Decimal('0.00')
        shipment.remaining_eta_min = 0
        if branch.location:
            shipment.current_location = branch.location
        shipment.history_log = append_history_log(
            shipment.history_log,
            f"Entregado en oficina {branch.name} a {received_by}"
            + (f" (Tercero autorizado C.I. {auth_doc})" if third_party_pickup else ""),
            request.user,
        )
        shipment.save()

        shipment.pieces.exclude(status__in=['missing', 'damaged_rejected']).update(
            status='delivered',
            current_branch=None,
            last_inspected_by=request.user,
            last_inspected_at=timezone.now(),
        )

        ShipmentEvent.objects.create(
            tenant=request.tenant,
            shipment=shipment,
            status='delivered',
            title=f"Entregado en {branch.name}" + (" (Tercero Autorizado)" if third_party_pickup else " al titular"),
            description=(
                f"Retirado por tercero autorizado {received_by} (C.I.: {auth_doc}) con autorización y fotocopia de C.I. del titular {shipment.recipient_name}. {note}".strip()
                if third_party_pickup
                else f"Retirado por {received_by} (C.I.: {shipment.recipient_document or 'verificada'}). {note}".strip()
            ),
            location=branch.location or shipment.destination_location,
            location_label=f"{branch.name} ({branch.city})",
            create_by=request.user,
        )

    messages.success(request, f"Guía {shipment.tracking_code} marcada como Entregada en {branch.name}.")
    return redirect(redirect_target)


@login_required
@tenant_required
@requires_functionality('operate_branch')
def branch_add_driver_view(request, pk):
    """Quickly register a new branch employee (driver or dispatcher) bound directly to `branch`."""
    branch = get_object_or_404(Branch, pk=pk)
    denied = _enforce_branch_access(request, branch)
    if denied:
        return denied
    if request.method != 'POST':
        return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=drivers")

    first_name = (request.POST.get('first_name') or '').strip()
    last_name = (request.POST.get('last_name') or '').strip()
    username = (request.POST.get('username') or '').strip().lower()
    phone = (request.POST.get('phone') or '').strip()
    role = (request.POST.get('role') or 'driver').strip()
    if role not in ('driver', 'dispatcher'):
        role = 'driver'
    password = (request.POST.get('password') or '').strip() or 'Demo1234!'

    if not username or not first_name:
        messages.error(request, 'Debes indicar al menos el nombre y usuario del empleado.')
        return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=drivers")

    if User.objects.filter(username=username).exists():
        messages.error(request, f"El usuario '{username}' ya existe. Elige otro nombre de usuario.")
        return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=drivers")

    employee = User.objects.create_user(
        username=username,
        password=password,
        first_name=first_name,
        last_name=last_name,
        phone=phone,
        email=f"{username}@urban.logistica",
        tenant=request.tenant,
        role=role,
        branch=branch,
        is_active=True,
    )
    messages.success(request, f"{employee.role_display} {employee.display_name} registrado en {branch.name}.")
    return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=drivers")


@login_required
@tenant_required
@requires_functionality('operate_branch')
def branch_add_vehicle_view(request, pk):
    """Quickly register a new fleet vehicle assigned directly to `branch`."""
    branch = get_object_or_404(Branch, pk=pk)
    denied = _enforce_branch_access(request, branch)
    if denied:
        return denied
    if request.method != 'POST':
        return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=vehicles")

    plate = (request.POST.get('plate') or '').strip().upper()
    brand_model = (request.POST.get('brand_model') or '').strip()
    vehicle_type = (request.POST.get('vehicle_type') or 'van').strip()
    max_capacity = q2(request.POST.get('max_capacity_kg') or '800.00')
    driver_id = (request.POST.get('assigned_driver') or '').strip()

    if not plate or not brand_model:
        messages.error(request, 'Debes indicar la placa y marca/modelo del vehículo.')
        return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=vehicles")

    if Vehicle.objects.filter(plate__iexact=plate).exists():
        messages.error(request, f"Ya existe un vehículo registrado con la placa {plate}.")
        return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=vehicles")

    driver = (
        User.objects.filter(pk=int(driver_id), tenant=request.tenant, role='driver', branch=branch).first()
        if driver_id.isdigit()
        else None
    )

    vehicle = Vehicle.objects.create(
        tenant=request.tenant,
        plate=plate,
        brand_model=brand_model,
        vehicle_type=vehicle_type,
        max_capacity_kg=max_capacity,
        home_branch=branch,
        assigned_driver=driver,
        status='available',
        current_location=branch.location,
        active=True,
    )
    messages.success(request, f"Vehículo {vehicle.plate} ({vehicle.brand_model}) asignado a {branch.name}.")
    return redirect(f"{reverse('logistics:branch_portal', args=[branch.pk])}?tab=vehicles")


@login_required
@tenant_required
@requires_functionality('manage_branches')
def branch_list_view(request):
    all_qs = Branch.objects.select_related('parent_hub').annotate(
        children_count=Count('child_branches', filter=Q(child_branches__active=True), distinct=True),
    )
    all_branches_list = list(all_qs)
    principal_count = sum(1 for b in all_branches_list if b.branch_level == 'principal')
    primary_count = sum(1 for b in all_branches_list if b.branch_level == 'primary')
    secondary_count = sum(1 for b in all_branches_list if b.branch_level == 'secondary')
    acopio_count = sum(1 for b in all_branches_list if b.is_collection_center)

    level_filter = (request.GET.get('level') or '').strip()
    region_filter = (request.GET.get('region') or '').strip()
    q = (request.GET.get('q') or '').strip()

    filtered = all_qs
    if level_filter == 'acopio':
        filtered = filtered.filter(is_collection_center=True)
    elif level_filter in ('principal', 'primary', 'secondary'):
        filtered = filtered.filter(branch_level=level_filter)
    if region_filter:
        filtered = filtered.filter(region=region_filter)
    if q:
        filtered = filtered.filter(
            Q(name__icontains=q) | Q(code__icontains=q) | Q(city__icontains=q) | Q(state__icontains=q)
        )

    level_order = {'principal': 0, 'primary': 1, 'secondary': 2}
    branches = sorted(
        list(filtered),
        key=lambda b: (level_order.get(b.branch_level, 9), b.region, b.state, b.city, b.name),
    )

    branches_geo = [
        {
            'id': b.id,
            'name': b.name,
            'code': b.code,
            'city': b.city,
            'state': b.state,
            'address': b.address,
            'lat': b.latitude,
            'lng': b.longitude,
            'is_hub': b.is_hub,
            'branch_level': b.branch_level,
            'branch_level_display': b.get_branch_level_display(),
            'is_collection_center': b.is_collection_center,
            'region_display': b.get_region_display(),
            'parent_hub_name': b.parent_hub.name if b.parent_hub else '',
            'is_franchise': b.is_franchise,
            'active': b.active,
        }
        for b in branches if b.latitude and b.longitude
    ]
    return render(request, 'branches/branch_list.html', {
        'branches': branches,
        'branches_geo': branches_geo,
        'total_count': len(all_branches_list),
        'principal_count': principal_count,
        'primary_count': primary_count,
        'secondary_count': secondary_count,
        'acopio_count': acopio_count,
        'level_filter': level_filter,
        'region_filter': region_filter,
        'q': q,
        'region_choices': Branch.REGION_CHOICES,
    })


@login_required
@requires_functionality('manage_affiliates')
def branch_affiliates_view(request):
    """
    Manage URBAN Network Branches clearly split between:
    - Sucursales Propias (branch_type='own')
    - Sucursales Afiliadas / Agentes Franquiciados (branch_type='franchise') connected to URBAN traceability.
    """
    from logistics.models import Organization
    tenant = getattr(request, 'tenant', None)
    if tenant is None and request.user.is_super_admin:
        tenant = (
            Organization.objects.filter(organization_type='urban_network').order_by('id').first()
            or Organization.objects.filter(active=True).order_by('id').first()
        )
        if tenant:
            request.session['active_tenant_id'] = tenant.id
            request.tenant = tenant

    if not tenant:
        messages.warning(request, 'No hay una red operativa activa configurada.')
        return redirect('logistics:dashboard')

    qs = (
        Branch.all_objects.filter(tenant=tenant)
        .annotate(
            sent_count=Count('origin_shipments', distinct=True),
            received_count=Count('destination_shipments', distinct=True),
            staff_count=Count('staff', filter=Q(staff__is_active=True), distinct=True),
            vehicles_count=Count('vehicles', filter=Q(vehicles__active=True), distinct=True),
        )
        .order_by('-is_hub', 'city', 'name')
    )
    franchise_branches = list(qs.filter(branch_type='franchise'))
    own_branches = list(qs.filter(branch_type='own'))
    total_franchise_fees = sum((b.franchise_monthly_fee for b in franchise_branches if b.active), Decimal('0.00'))

    from .pagination import paginate_queryset
    franchise_page_obj, franchise_per_page = paginate_queryset(
        request, franchise_branches, page_param='page_f', per_page_param='per_page_f'
    )
    own_page_obj, own_per_page = paginate_queryset(
        request, own_branches, page_param='page_o', per_page_param='per_page_o'
    )

    return render(request, 'branches/branch_affiliates.html', {
        'network_org': tenant,
        'franchise_branches': franchise_page_obj.object_list,
        'franchise_total_count': len(franchise_branches),
        'franchise_page_obj': franchise_page_obj,
        'franchise_per_page': franchise_per_page,
        'own_branches': own_page_obj.object_list,
        'own_total_count': len(own_branches),
        'own_page_obj': own_page_obj,
        'own_per_page': own_per_page,
        'total_franchise_fees': total_franchise_fees,
    })


@login_required
@tenant_required
@requires_functionality('manage_branches')
def branch_create_view(request):
    initial = {}
    pre_type = (request.GET.get('branch_type') or '').strip()
    if pre_type in ('own', 'franchise'):
        initial['branch_type'] = pre_type
    if request.method == 'POST':
        form = BranchForm(request.POST, tenant=request.tenant)
        if form.is_valid():
            branch = form.save(commit=False)
            branch.tenant = request.tenant
            branch.save()
            kind_lbl = 'Sucursal Afiliada (Franquicia)' if branch.is_franchise else 'Sucursal Propia'
            messages.success(request, f"{kind_lbl} '{branch.name}' creada y conectada a la red operativa.")
            if branch.is_franchise:
                return redirect('logistics:branch_affiliates')
            return redirect('logistics:branch_list')
    else:
        form = BranchForm(initial=initial, tenant=request.tenant)
    return render(request, 'branches/branch_form.html', {
        'form': form,
        'is_edit': False,
        'is_franchise_flow': pre_type == 'franchise',
    })


@login_required
@tenant_required
@requires_functionality('manage_branches')
def branch_update_view(request, pk):
    branch = get_object_or_404(Branch, pk=pk)
    if request.method == 'POST':
        form = BranchForm(request.POST, instance=branch, tenant=request.tenant)
        if form.is_valid():
            form.save()
            messages.success(request, f"Sucursal '{branch.name}' actualizada.")
            return redirect('logistics:branch_list')
    else:
        form = BranchForm(instance=branch, tenant=request.tenant)
    return render(request, 'branches/branch_form.html', {'form': form, 'branch': branch, 'is_edit': True})


@login_required
@tenant_required
def api_nearest_branch(request):
    """PostGIS spatial endpoint returning the closest active agency to a given (lat, lng)."""
    try:
        lat = float(request.GET.get('lat'))
        lng = float(request.GET.get('lng'))
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Coordenadas inválidas.'}, status=400)

    nearest = find_nearest_branch(request.tenant, lat, lng)
    if not nearest:
        return JsonResponse({'success': False, 'error': 'No hay sucursales activas configuradas.'}, status=404)

    return JsonResponse({
        'success': True,
        'branch': {
            'id': nearest['id'],
            'name': nearest['name'],
            'code': nearest['code'],
            'city': nearest['city'],
            'address': nearest['address'],
            'lat': nearest['lat'],
            'lng': nearest['lng'],
            'distance_km': float(nearest['distance_km']),
        },
    })
