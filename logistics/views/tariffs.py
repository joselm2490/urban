from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from logistics.decorators import requires_functionality, tenant_required
from logistics.forms import TariffRuleForm
from logistics.models import TariffRule


@login_required
@tenant_required
@requires_functionality('manage_tariffs')
def tariff_list_view(request):
    tariffs = TariffRule.objects.all()
    from .pagination import paginate_queryset
    page_obj, per_page = paginate_queryset(request, tariffs)
    return render(request, 'tariffs/tariff_list.html', {
        'tariffs': page_obj.object_list,
        'page_obj': page_obj,
        'per_page': per_page,
    })


@login_required
@tenant_required
@requires_functionality('manage_tariffs')
def tariff_create_view(request):
    if request.method == 'POST':
        form = TariffRuleForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.tenant = request.tenant
            obj.save()
            messages.success(request, f"Tarifa '{obj.name}' creada correctamente.")
            return redirect('logistics:tariff_list')
    else:
        form = TariffRuleForm()
    return render(request, 'tariffs/tariff_form.html', {'form': form, 'is_edit': False})


@login_required
@tenant_required
@requires_functionality('manage_tariffs')
def tariff_update_view(request, pk):
    tariff = get_object_or_404(TariffRule, pk=pk)
    if request.method == 'POST':
        form = TariffRuleForm(request.POST, instance=tariff)
        if form.is_valid():
            form.save()
            messages.success(request, f"Tarifa '{tariff.name}' actualizada.")
            return redirect('logistics:tariff_list')
    else:
        form = TariffRuleForm(instance=tariff)
    return render(request, 'tariffs/tariff_form.html', {'form': form, 'tariff': tariff, 'is_edit': True})
