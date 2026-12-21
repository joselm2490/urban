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
from .common import _is_branch_restricted_employee, _enforce_branch_access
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

    from ..pagination import paginate_queryset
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
