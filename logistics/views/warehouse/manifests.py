from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import Branch, DispatchManifest, Shipment, ShipmentLeg, User, Vehicle
from logistics.services.custody import (
    create_dispatch_manifest,
    dispatch_shipment_leg,
    recommend_next_hop_for_shipment,
    warehouse_inspect_and_receive,
    warehouse_receive_manifest,
)
from .common import _resolve_warehouse_branch
@login_required
@tenant_required
@requires_functionality('operate_warehouse')
def warehouse_create_manifest_view(request, pk):
    """POST endpoint: Depositario groups multiple packages into a DispatchManifest for a branch driver."""
    branch = _resolve_warehouse_branch(request, branch_pk=pk)
    if request.method != 'POST':
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    if not request.user.is_super_admin and request.user.branch_id and request.user.branch_id != branch.id:
        messages.error(request, 'Solo puedes armar manifiestos desde tu sucursal asignada.')
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    shipment_ids = [int(x) for x in request.POST.getlist('shipment_ids') if str(x).isdigit()]
    to_branch_id = (request.POST.get('to_branch_id') or '').strip()
    driver_id = (request.POST.get('driver_id') or '').strip()
    vehicle_id = (request.POST.get('vehicle_id') or '').strip()
    note = (request.POST.get('note') or '').strip()
    return_tab = (request.POST.get('return_tab') or 'manifests').strip()
    depart_immediately = (request.POST.get('depart_immediately') or '').strip().lower() in ('1', 'true', 'on', 'yes')

    to_branch = Branch.objects.filter(pk=int(to_branch_id), active=True).first() if to_branch_id.isdigit() else None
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
    shipments = list(Shipment.objects.filter(pk__in=shipment_ids).select_related('origin_branch', 'destination_branch', 'current_branch'))

    try:
        manifest = create_dispatch_manifest(
            from_branch=branch,
            to_branch=to_branch,
            driver=driver,
            vehicle=vehicle,
            shipments=shipments,
            actor=request.user,
            note=note,
            depart_immediately=depart_immediately,
        )
        if depart_immediately:
            messages.success(
                request,
                f"Manifiesto {manifest.code} despachado y En Tránsito ({len(shipments)} paquete(s) hacia {to_branch.name} con {driver.display_name}).",
            )
        else:
            messages.success(
                request,
                f"Manifiesto {manifest.code} armado con {len(shipments)} paquete(s) hacia {to_branch.name} "
                f"para {driver.display_name}. El conductor debe revisar la lista dentro del vehículo antes de iniciar el viaje.",
            )
        return redirect(f"{reverse('logistics:warehouse_branch_portal', args=[branch.pk])}?tab=manifests")
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)
        return redirect(f"{reverse('logistics:warehouse_branch_portal', args=[branch.pk])}?tab={return_tab}")
@login_required
@tenant_required
@requires_functionality('operate_warehouse')
def warehouse_receive_manifest_view(request, pk, manifest_pk):
    """POST endpoint: Receiving Depositario verifies the entire manifest list and releases the driver."""
    branch = _resolve_warehouse_branch(request, branch_pk=pk)
    if request.method != 'POST':
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    if not request.user.is_super_admin and request.user.branch_id and request.user.branch_id != branch.id:
        messages.error(request, 'Solo puedes recibir manifiestos en tu sucursal asignada.')
        return redirect('logistics:warehouse_branch_portal', pk=branch.pk)

    manifest = get_object_or_404(
        DispatchManifest.objects.select_related('from_branch', 'to_branch', 'driver', 'vehicle')
        .prefetch_related('legs__shipment__pieces'),
        pk=manifest_pk,
    )
    received_leg_ids = {int(x) for x in request.POST.getlist('received_leg_ids') if str(x).isdigit()}
    receiving_notes = (request.POST.get('receiving_notes') or '').strip()

    leg_decisions = {}
    for leg in manifest.legs.all():
        has_pieces = request.POST.get(f'leg_has_pieces_{leg.id}') == '1'
        piece_ids = (
            [int(x) for x in request.POST.getlist(f'leg_pieces_{leg.id}') if str(x).isdigit()]
            if has_pieces
            else None
        )
        leg_decisions[leg.id] = {
            'received': leg.id in received_leg_ids,
            'condition': (request.POST.get(f'leg_condition_{leg.id}') or 'good').strip(),
            'notes': (request.POST.get(f'leg_note_{leg.id}') or '').strip(),
            'received_piece_ids': piece_ids,
        }

    try:
        res = warehouse_receive_manifest(
            manifest=manifest,
            branch=branch,
            custodian_user=request.user,
            leg_decisions=leg_decisions,
            notes=receiving_notes,
        )
        drv_name = manifest.driver.display_name if manifest.driver else 'el conductor'
        if res['issues_count'] > 0:
            messages.warning(
                request,
                f"Manifiesto {manifest.code} cerrado con novedades: {res['received_ok_count']} conforme(s) y "
                f"{res['issues_count']} con daño/faltante. Revisión firmada por {request.user.display_name}.",
            )
        else:
            messages.success(
                request,
                f"Manifiesto {manifest.code} verificado y recibido conforme ({res['received_ok_count']} paquetes). "
                f"Obligación de {drv_name} cumplida; paquetes listos en custodia de {branch.name}.",
            )
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)

    return redirect(f"{reverse('logistics:warehouse_branch_portal', args=[branch.pk])}?tab=incoming")
