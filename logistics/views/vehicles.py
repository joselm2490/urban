from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from logistics.decorators import requires_functionality, tenant_required
from logistics.forms import VehicleForm
from logistics.models import Vehicle


def _scoped_branch(user):
    if user and user.is_authenticated and not user.is_super_admin and user.branch_id:
        return user.branch
    return None


@login_required
@tenant_required
@requires_functionality('manage_vehicles')
def vehicle_list_view(request):
    user_branch = _scoped_branch(request.user)
    vehicles = Vehicle.objects.select_related('home_branch', 'assigned_driver').all()
    if user_branch:
        vehicles = vehicles.filter(home_branch=user_branch)
    from .pagination import paginate_queryset
    page_obj, per_page = paginate_queryset(request, vehicles)
    return render(request, 'vehicles/vehicle_list.html', {
        'vehicles': page_obj.object_list,
        'page_obj': page_obj,
        'per_page': per_page,
    })


@login_required
@tenant_required
@requires_functionality('manage_vehicles')
def vehicle_create_view(request):
    user_branch = _scoped_branch(request.user)
    if request.method == 'POST':
        form = VehicleForm(request.POST, tenant=request.tenant, branch=user_branch)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.tenant = request.tenant
            if user_branch:
                obj.home_branch = user_branch
            if obj.home_branch and obj.home_branch.location:
                obj.current_location = obj.home_branch.location
            obj.save()
            messages.success(request, f"Vehículo '{obj.plate}' agregado a la flota.")
            return redirect('logistics:vehicle_list')
    else:
        form = VehicleForm(tenant=request.tenant, branch=user_branch)
    return render(request, 'vehicles/vehicle_form.html', {'form': form, 'is_edit': False})


@login_required
@tenant_required
@requires_functionality('manage_vehicles')
def vehicle_update_view(request, pk):
    user_branch = _scoped_branch(request.user)
    if user_branch:
        vehicle = Vehicle.objects.filter(pk=pk, home_branch=user_branch).first()
        if not vehicle:
            messages.error(request, 'No puedes ver ni editar vehículos de otra sucursal.')
            return redirect('logistics:vehicle_list')
    else:
        vehicle = get_object_or_404(Vehicle, pk=pk)
    if request.method == 'POST':
        form = VehicleForm(request.POST, instance=vehicle, tenant=request.tenant, branch=user_branch)
        if form.is_valid():
            obj = form.save(commit=False)
            if user_branch:
                obj.home_branch = user_branch
            obj.save()
            messages.success(request, f"Vehículo '{vehicle.plate}' actualizado.")
            return redirect('logistics:vehicle_list')
    else:
        form = VehicleForm(instance=vehicle, tenant=request.tenant, branch=user_branch)
    return render(request, 'vehicles/vehicle_form.html', {'form': form, 'vehicle': vehicle, 'is_edit': True})
