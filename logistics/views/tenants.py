import re
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from logistics.decorators import requires_role
from logistics.forms import OrganizationForm
from logistics.models import Organization, SubscriptionPlan, SystemPaletteConfig


@login_required
@requires_role('super_admin')
def tenant_list_view(request):
    """Manage external independent companies renting the software (Alquiler del Sistema / SaaS Marca Blanca)."""
    orgs = (
        Organization.objects.filter(organization_type='saas_rental')
        .select_related('plan')
        .annotate(
            shipments_count=Count('shipments', distinct=True),
            users_count=Count('users', distinct=True),
            branches_count=Count('branchs', distinct=True),
        )
        .order_by('-active', 'name')
    )
    plans = SubscriptionPlan.objects.all()
    return render(request, 'saas/tenant_list.html', {'orgs': orgs, 'plans': plans})


@login_required
@requires_role('super_admin')
def tenant_create_view(request):
    if request.method == 'POST':
        form = OrganizationForm(request.POST)
        if form.is_valid():
            org = form.save(commit=False)
            org.organization_type = 'saas_rental'
            org.save()
            messages.success(request, f"Cliente de Alquiler SaaS '{org.name}' registrado con espacio 100% aislado.")
            return redirect('logistics:saas_tenants')
    else:
        form = OrganizationForm()
    return render(request, 'saas/tenant_form.html', {'form': form, 'is_edit': False})


@login_required
@requires_role('super_admin')
def tenant_update_view(request, pk):
    org = get_object_or_404(Organization, pk=pk)
    if request.method == 'POST':
        form = OrganizationForm(request.POST, instance=org)
        if form.is_valid():
            form.save()
            messages.success(request, f"Empresa '{org.name}' actualizada.")
            return redirect('logistics:saas_tenants')
    else:
        form = OrganizationForm(instance=org)
    return render(request, 'saas/tenant_form.html', {'form': form, 'org': org, 'is_edit': True})


@login_required
@requires_role('super_admin')
def tenant_switch_view(request):
    """Allows Super Admin to enter any tenant's isolated workspace or return to Global SaaS view."""
    tenant_id = request.POST.get('tenant_id') or request.GET.get('tenant_id', '')
    if tenant_id == 'global' or not tenant_id:
        request.session.pop('active_tenant_id', None)
        messages.info(request, 'Vista cambiada a Super Admin Global SaaS.')
        return redirect('logistics:dashboard')

    org = get_object_or_404(Organization, pk=tenant_id)
    request.session['active_tenant_id'] = org.id
    messages.success(request, f"Operando en el espacio aislado de: {org.name}")
    return redirect('logistics:dashboard')


_HEX_RE = re.compile(r'^#[0-9A-Fa-f]{6}$')


@login_required
@requires_role('super_admin')
def company_config_view(request):
    """SuperAdmin-only module: Configuración Compañía (System Palette & Brand Defaults)."""
    palette = SystemPaletteConfig.get_active()
    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        if action == 'reset':
            for field, val in SystemPaletteConfig.DEFAULT_PALETTE.items():
                setattr(palette, field, val)
            palette.save()
            Organization.objects.all().update(
                primary_color=palette.primary_color,
                secondary_color=palette.secondary_color,
            )
            messages.success(request, 'Paleta predeterminada de UrbiKargo restaurada correctamente.')
            return redirect('logistics:company_config')

        primary = (request.POST.get('primary_color') or '').strip().upper()
        secondary = (request.POST.get('secondary_color') or '').strip().upper()
        background = (request.POST.get('background_color') or '').strip().upper()
        success = (request.POST.get('success_color') or '').strip().upper()

        if all(_HEX_RE.match(c) for c in (primary, secondary, background, success)):
            palette.primary_color = primary
            palette.secondary_color = secondary
            palette.background_color = background
            palette.success_color = success
            palette.save()
            Organization.objects.all().update(
                primary_color=primary,
                secondary_color=secondary,
            )
            messages.success(request, 'Configuración de paleta del sistema actualizada.')
            return redirect('logistics:company_config')
        messages.error(request, 'Verifica que todos los colores tengan formato HEX válido (#RRGGBB).')

    return render(request, 'saas/company_config.html', {
        'palette': palette,
        'defaults': SystemPaletteConfig.DEFAULT_PALETTE,
    })
