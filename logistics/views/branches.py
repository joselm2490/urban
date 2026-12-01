from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from logistics.decorators import requires_role, tenant_required
from logistics.forms import BranchForm
from logistics.models import Branch
from logistics.services.pricing import find_nearest_branch


@login_required
@tenant_required
@requires_role('company_admin')
def branch_list_view(request):
    branches = list(Branch.objects.all())
    branches_geo = [
        {
            'id': b.id,
            'name': b.name,
            'code': b.code,
            'city': b.city,
            'address': b.address,
            'lat': b.latitude,
            'lng': b.longitude,
            'is_hub': b.is_hub,
            'active': b.active,
        }
        for b in branches if b.latitude and b.longitude
    ]
    return render(request, 'branches/branch_list.html', {
        'branches': branches,
        'branches_geo': branches_geo,
    })


@login_required
@tenant_required
@requires_role('company_admin')
def branch_create_view(request):
    if request.method == 'POST':
        form = BranchForm(request.POST)
        if form.is_valid():
            branch = form.save(commit=False)
            branch.tenant = request.tenant
            branch.save()
            messages.success(request, f"Sucursal '{branch.name}' creada con coordenadas PostGIS.")
            return redirect('logistics:branch_list')
    else:
        form = BranchForm()
    return render(request, 'branches/branch_form.html', {'form': form, 'is_edit': False})


@login_required
@tenant_required
@requires_role('company_admin')
def branch_update_view(request, pk):
    branch = get_object_or_404(Branch, pk=pk)
    if request.method == 'POST':
        form = BranchForm(request.POST, instance=branch)
        if form.is_valid():
            form.save()
            messages.success(request, f"Sucursal '{branch.name}' actualizada.")
            return redirect('logistics:branch_list')
    else:
        form = BranchForm(instance=branch)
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
