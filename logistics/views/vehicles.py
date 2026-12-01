from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from logistics.decorators import requires_role, tenant_required
from logistics.forms import VehicleForm
from logistics.models import Vehicle


@login_required
@tenant_required
@requires_role('company_admin')
def vehicle_list_view(request):
    vehicles = Vehicle.objects.select_related('home_branch', 'assigned_driver').all()
    return render(request, 'vehicles/vehicle_list.html', {'vehicles': vehicles})


@login_required
@tenant_required
@requires_role('company_admin')
def vehicle_create_view(request):
    if request.method == 'POST':
        form = VehicleForm(request.POST, tenant=request.tenant)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.tenant = request.tenant
            if obj.home_branch and obj.home_branch.location:
                obj.current_location = obj.home_branch.location
            obj.save()
            messages.success(request, f"Vehículo '{obj.plate}' agregado a la flota.")
            return redirect('logistics:vehicle_list')
    else:
        form = VehicleForm(tenant=request.tenant)
    return render(request, 'vehicles/vehicle_form.html', {'form': form, 'is_edit': False})


@login_required
@tenant_required
@requires_role('company_admin')
def vehicle_update_view(request, pk):
    vehicle = get_object_or_404(Vehicle, pk=pk)
    if request.method == 'POST':
        form = VehicleForm(request.POST, instance=vehicle, tenant=request.tenant)
        if form.is_valid():
            form.save()
            messages.success(request, f"Vehículo '{vehicle.plate}' actualizado.")
            return redirect('logistics:vehicle_list')
    else:
        form = VehicleForm(instance=vehicle, tenant=request.tenant)
    return render(request, 'vehicles/vehicle_form.html', {'form': form, 'vehicle': vehicle, 'is_edit': True})
