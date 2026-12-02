from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from logistics.decorators import requires_role, tenant_required
from logistics.models import Branch, Shipment, ShipmentLeg, User, Vehicle
from logistics.services.custody import (
    dispatch_shipment_leg,
    recommend_next_hop_for_shipment,
    warehouse_inspect_and_receive,
)


def _resolve_warehouse_branch(request, branch_pk=None):
    """
    Resolve the active branch for the Warehouse portal:
    - Branch-bound employees ('warehouse', 'company_admin') are strictly locked to `request.user.branch`.
    - Super Admins can inspect any active branch via `branch_pk` or `?branch=`.
    """
    user = request.user
    if not user.is_super_admin and user.branch_id:
        branch = get_object_or_404(Branch.objects.select_related('parent_hub'), pk=user.branch_id)
        if branch_pk and int(branch_pk) != branch.id:
            messages.warning(
                request,
                f"Tu cuenta de Depósito pertenece a {branch.name}. Solo puedes recibir y despachar en tu sucursal asignada.",
            )
        return branch

    chosen_id = branch_pk or request.GET.get('branch') or user.branch_id
    if chosen_id and str(chosen_id).isdigit():
        b = Branch.objects.select_related('parent_hub').filter(pk=int(chosen_id), active=True).first()
        if b:
            return b
    return Branch.objects.select_related('parent_hub').filter(active=True).order_by('-is_hub', 'id').first()


@login_required
@tenant_required
@requires_role('warehouse', 'company_admin')
def warehouse_portal_view(request, pk=None):
    """
    Dedicated Warehouse Custodian (`Depositario / Depósito`) Console:
    1. Incoming packages heading to this branch (`Por Recibir e Inspeccionar`) — verifies physical condition
       so drivers cannot claim delivery without Depositario sign-off, and damaged parcels are rejected/returned.
    2. Relay packages in custody of this warehouse (`En Custodia para Transbordo`) — assign next driver & vehicle.
    3. Newly registered origin packages (`En Depósito Origen por Despachar`) — dispatch Leg #1.
    4. Recent inspection & custody log (`Actas de Recepción e Inspección`).
    """
    branch = _resolve_warehouse_branch(request, branch_pk=pk)
    if not branch:
        messages.warning(request, 'No hay sucursales activas configuradas.')
        return redirect('logistics:dashboard')

    if not request.user.is_super_admin and request.user.branch_id and pk and int(pk) != branch.id:
        return redirect('logistics:warehouse_branch_portal', pk=branch.id)

    active_tab = (request.GET.get('tab') or 'incoming').strip()
    all_branches = list(
        Branch.objects.select_related('parent_hub')
        .filter(active=True)
        .order_by('-is_hub', 'branch_level', 'city', 'name')
    )
    other_branches = [b for b in all_branches if b.id != branch.id]

    # Drivers & Vehicles available at THIS branch for outgoing/transshipment legs
    branch_drivers = list(
        User.objects.filter(tenant=request.tenant, branch=branch, role='driver', is_active=True)
        .order_by('first_name', 'username')
    )
    branch_vehicles = list(
        Vehicle.objects.filter(home_branch=branch, active=True).order_by('plate')
    )
    warehouse_staff = list(
        User.objects.filter(tenant=request.tenant, branch=branch, role='warehouse', is_active=True)
        .order_by('first_name', 'username')
    )

    base_qs = Shipment.objects.select_related(
        'origin_branch', 'destination_branch', 'current_branch',
        'target_branch', 'assigned_driver', 'assigned_vehicle',
    ).prefetch_related('legs__from_branch', 'legs__to_branch', 'legs__driver', 'legs__received_by')

    # 1. INCOMING TO THIS WAREHOUSE (awaiting Depositario inspection & signature)
    incoming_shipments = list(
        base_qs.filter(
            Q(target_branch=branch)
            | (
                Q(target_branch__isnull=True, destination_branch=branch)
                & Q(status__in=['in_transit', 'out_for_delivery'])
            )
        )
        .exclude(status__in=['at_destination_branch', 'at_relay_branch', 'delivered', 'cancelled', 'returned_to_origin'])
        .order_by('-write_date')
    )
    dock_arrived_count = sum(
        1 for s in incoming_shipments if s.active_leg and s.active_leg.status == 'driver_arrived'
    )

    # 2. IN WAREHOUSE CUSTODY FOR TRANSSHIPMENT (Relevo / Transbordo)
    relay_custody_shipments = list(
        base_qs.filter(current_branch=branch)
        .filter(
            Q(status__in=['at_relay_branch', 'damaged_return'])
            | (~Q(destination_branch=branch) & ~Q(origin_branch=branch))
        )
        .exclude(status__in=['delivered', 'cancelled', 'returned_to_origin'])
        .order_by('-write_date')
    )
    for s in relay_custody_shipments:
        dest_target = s.origin_branch if s.status == 'damaged_return' else s.destination_branch
        rec = recommend_next_hop_for_shipment(branch, dest_target)
        s.recommended_next_hop = rec.get('next_hop')
        s.routing_reason = rec.get('reason', '')

    # 3. ORIGIN PACKAGES IN THIS BRANCH AWAITING FIRST DISPATCH (Leg #1)
    origin_pending_shipments = list(
        base_qs.filter(
            origin_branch=branch,
            status__in=['created', 'assigned'],
        ).order_by('-create_date')
    )
    for s in origin_pending_shipments:
        rec = recommend_next_hop_for_shipment(branch, s.destination_branch)
        s.recommended_next_hop = rec.get('next_hop')
        s.routing_reason = rec.get('reason', '')

    # 4. READY AT COUNTER (already inspected & ready for Taquilla to hand to customer, or returned damaged at origin)
    ready_counter_count = Shipment.objects.filter(
        destination_branch=branch,
        status='at_destination_branch',
    ).count()

    # 5. RECENT INSPECTION LOGS AT THIS WAREHOUSE
    recent_inspections = list(
        ShipmentLeg.objects.select_related(
            'shipment', 'from_branch', 'to_branch', 'driver', 'vehicle', 'received_by'
        )
        .filter(to_branch=branch)
        .exclude(status__in=['in_transit', 'driver_arrived'])
        .order_by('-received_at', '-write_date')[:25]
    )

    return render(request, 'warehouse/warehouse_portal.html', {
        'branch': branch,
        'can_switch_branches': bool(request.user.is_super_admin),
        'all_branches': all_branches,
        'other_branches': other_branches,
        'active_tab': active_tab,
        'incoming_shipments': incoming_shipments,
        'dock_arrived_count': dock_arrived_count,
        'relay_custody_shipments': relay_custody_shipments,
        'origin_pending_shipments': origin_pending_shipments,
        'ready_counter_count': ready_counter_count,
        'recent_inspections': recent_inspections,
        'branch_drivers': branch_drivers,
        'branch_vehicles': branch_vehicles,
        'warehouse_staff': warehouse_staff,
    })


@login_required
@tenant_required
@requires_role('warehouse', 'company_admin')
def warehouse_inspect_shipment_view(request, pk):
    """POST endpoint where a Depositario inspects physical condition and confirms or rejects/returns arrival."""
    branch = _resolve_warehouse_branch(request, branch_pk=pk)
    if request.method != 'POST':
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    if not request.user.is_super_admin and request.user.branch_id and request.user.branch_id != branch.id:
        messages.error(request, 'Solo puedes registrar recepciones físicas en tu propia sucursal asignada.')
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    tracking_code = (request.POST.get('tracking_code') or '').strip().upper()
    condition_status = (request.POST.get('condition_status') or 'good').strip()
    inspection_notes = (request.POST.get('inspection_notes') or '').strip()
    receive_mode = (request.POST.get('receive_mode') or 'auto').strip()
    return_tab = (request.POST.get('return_tab') or 'incoming').strip()

    shipment = Shipment.objects.select_related(
        'origin_branch', 'destination_branch', 'current_branch', 'target_branch', 'assigned_driver', 'assigned_vehicle'
    ).filter(tracking_code__iexact=tracking_code).first()

    if not shipment:
        messages.error(request, f"No se encontró ninguna guía con código '{tracking_code}'.")
        return redirect(f"{reverse('logistics:warehouse_branch_portal', args=[branch.pk])}?tab={return_tab}")

    try:
        result = warehouse_inspect_and_receive(
            shipment=shipment,
            branch=branch,
            custodian_user=request.user,
            condition_status=condition_status,
            inspection_notes=inspection_notes,
            receive_mode=receive_mode,
        )
        action = result['action']
        if action in ('rejected_and_returning', 'returned_at_origin'):
            messages.warning(
                request,
                f"Guía {shipment.tracking_code} RECHAZADA POR DAÑO en {branch.name}. "
                f"Se registró acta de avería y orden de devolución.",
            )
            next_tab = 'history'
        elif action == 'received_relay':
            messages.success(
                request,
                f"Guía {shipment.tracking_code} recibida y verificada en Depósito {branch.name}. "
                f"Lista en custodia para despachar siguiente tramo (Transbordo).",
            )
            next_tab = 'relay'
        else:
            messages.success(
                request,
                f"Guía {shipment.tracking_code} recibida y verificada por Depósito en {branch.name}. "
                f"Habilitada para entrega en Taquilla.",
            )
            next_tab = 'incoming'
        return redirect(f"{reverse('logistics:warehouse_branch_portal', args=[branch.pk])}?tab={next_tab}")
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)
        return redirect(f"{reverse('logistics:warehouse_branch_portal', args=[branch.pk])}?tab={return_tab}")


@login_required
@tenant_required
@requires_role('warehouse', 'company_admin')
def warehouse_dispatch_leg_view(request, pk, shipment_pk):
    """POST endpoint where Depositario dispatches an origin or transshipment (`relevo`) leg with a branch driver."""
    branch = _resolve_warehouse_branch(request, branch_pk=pk)
    if request.method != 'POST':
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    if not request.user.is_super_admin and request.user.branch_id and request.user.branch_id != branch.id:
        messages.error(request, 'Solo puedes despachar tramos desde tu sucursal asignada.')
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    shipment = get_object_or_404(
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'current_branch'),
        pk=shipment_pk,
    )
    driver_id = (request.POST.get('driver_id') or '').strip()
    vehicle_id = (request.POST.get('vehicle_id') or '').strip()
    next_branch_id = (request.POST.get('next_branch_id') or '').strip()
    note = (request.POST.get('note') or '').strip()
    return_tab = (request.POST.get('return_tab') or 'relay').strip()

    driver = (
        User.objects.filter(pk=int(driver_id), tenant=request.tenant, role='driver', branch=branch, is_active=True).first()
        if driver_id.isdigit()
        else None
    )
    vehicle = (
        Vehicle.objects.filter(pk=int(vehicle_id), home_branch=branch, active=True).first()
        if vehicle_id.isdigit()
        else None
    )
    to_branch = (
        Branch.objects.filter(pk=int(next_branch_id), active=True).first()
        if next_branch_id.isdigit()
        else shipment.destination_branch
    )

    is_return = shipment.status == 'damaged_return'
    if is_return and not next_branch_id.isdigit() and shipment.origin_branch:
        to_branch = shipment.origin_branch

    try:
        leg = dispatch_shipment_leg(
            shipment=shipment,
            from_branch=branch,
            to_branch=to_branch,
            driver=driver,
            vehicle=vehicle,
            actor=request.user,
            note=note,
            is_return_leg=is_return,
        )
        messages.success(
            request,
            f"Tramo #{leg.leg_number} despachado: {shipment.tracking_code} salió de {branch.name} hacia "
            f"{to_branch.name} con el conductor {driver.display_name}. "
            f"Quedará bajo su responsabilidad hasta que el Depositario de {to_branch.name} firme recepción.",
        )
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)

    return redirect(f"{reverse('logistics:warehouse_branch_portal', args=[branch.pk])}?tab={return_tab}")
