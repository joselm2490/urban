from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from logistics.decorators import requires_role, tenant_required
from logistics.forms import TenantUserForm
from logistics.models import User


@login_required
@tenant_required
@requires_role('company_admin')
def user_list_view(request):
    users = User.objects.filter(tenant=request.tenant).select_related('branch').order_by('role', 'username')
    return render(request, 'users/user_list.html', {'users': users})


@login_required
@tenant_required
@requires_role('company_admin')
def user_create_view(request):
    if request.method == 'POST':
        form = TenantUserForm(request.POST, tenant=request.tenant)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.tenant = request.tenant
            obj.set_password(form.cleaned_data['password'])
            obj.save()
            messages.success(request, f"Empleado '{obj.display_name}' registrado correctamente.")
            return redirect('logistics:user_list')
    else:
        form = TenantUserForm(tenant=request.tenant)
    return render(request, 'users/user_form.html', {'form': form, 'is_edit': False})


@login_required
@tenant_required
@requires_role('company_admin')
def user_update_view(request, pk):
    employee = get_object_or_404(User, pk=pk, tenant=request.tenant)
    if request.method == 'POST':
        form = TenantUserForm(request.POST, instance=employee, tenant=request.tenant)
        if form.is_valid():
            obj = form.save(commit=False)
            raw_pwd = form.cleaned_data.get('password')
            if raw_pwd:
                obj.set_password(raw_pwd)
            obj.save()
            messages.success(request, f"Empleado '{obj.display_name}' actualizado.")
            return redirect('logistics:user_list')
    else:
        form = TenantUserForm(instance=employee, tenant=request.tenant)
    return render(request, 'users/user_form.html', {'form': form, 'employee': employee, 'is_edit': True})
