import os
from django.conf import settings


def _compute_static_version():
    """Return latest mtime of compiled CSS and JS assets so browsers never serve stale files."""
    base_dir = getattr(settings, 'BASE_DIR', None)
    if base_dir:
        paths = [os.path.join(base_dir, 'logistics', 'static', 'css', 'output.css')]
        js_dir = os.path.join(base_dir, 'logistics', 'static', 'js')
        if os.path.isdir(js_dir):
            for fname in os.listdir(js_dir):
                if fname.endswith('.js'):
                    paths.append(os.path.join(js_dir, fname))
        mtimes = [int(os.path.getmtime(p)) for p in paths if os.path.exists(p)]
        if mtimes:
            return str(max(mtimes))
    return getattr(settings, 'STATIC_BUILD_VERSION', '1')


def tenant_config(request):
    """Inject active tenant branding and global SaaS tenant switcher list."""
    tenant = getattr(request, 'tenant', None)
    available_tenants = []
    user = getattr(request, 'user', None)
    if user and user.is_authenticated and getattr(user, 'is_super_admin', False):
        try:
            from logistics.models.tenant import Organization
            available_tenants = list(Organization.objects.all().order_by('name'))
        except Exception:
            available_tenants = []

    available_branches = []
    if tenant and user and user.is_authenticated:
        try:
            from logistics.models.branch import Branch
            available_branches = list(
                Branch.all_objects.filter(tenant=tenant, active=True).order_by('-is_hub', 'city', 'name')
            )
        except Exception:
            available_branches = []

    system_palette = {
        'primary_color': '#FF4D00',
        'secondary_color': '#141517',
        'background_color': '#F6F5F0',
        'success_color': '#059669',
    }
    try:
        from logistics.models.tenant import SystemPaletteConfig
        pal = SystemPaletteConfig.get_active()
        system_palette = {
            'primary_color': pal.primary_color or '#FF4D00',
            'secondary_color': pal.secondary_color or '#141517',
            'background_color': pal.background_color or '#F6F5F0',
            'success_color': pal.success_color or '#059669',
        }
    except Exception:
        pass

    return {
        'active_tenant': tenant,
        'available_tenants': available_tenants,
        'available_branches': available_branches,
        'brand_name': tenant.name if tenant else 'UrbiKargo — Logística Urbana',
        'brand_primary_color': system_palette['primary_color'],
        'brand_secondary_color': system_palette['secondary_color'],
        'system_palette': system_palette,
        'static_build_version': _compute_static_version(),
        'demo_mode': getattr(settings, 'DEMO_MODE', True),
    }


def role_context(request):
    """Inject role flags for clean template navigation."""
    user = getattr(request, 'user', None)
    is_auth = bool(user and user.is_authenticated)
    is_super = bool(is_auth and user.is_super_admin)
    role = getattr(user, 'role', '') if is_auth else ''

    return {
        'is_super_admin': is_super,
        'is_company_admin': bool(is_super or role == 'company_admin'),
        'is_dispatcher': bool(is_super or role in ('company_admin', 'dispatcher')),
        'is_warehouse': bool(is_super or role in ('company_admin', 'warehouse')),
        'is_warehouse_only': bool(role == 'warehouse'),
        'is_branch_staff': bool(is_super or role in ('company_admin', 'dispatcher', 'warehouse')),
        'is_driver': bool(role == 'driver'),
        'user_role_code': 'super_admin' if is_super else role,
    }


def exchange_rate_context(request):
    """Inject daily official USD -> Bs. (BCV) exchange rate into all templates."""
    try:
        from logistics.services.currency import get_current_usd_rate
        rate_obj = get_current_usd_rate(auto_sync=True)
    except Exception:
        rate_obj = None

    return {
        'current_usd_rate': rate_obj,
        'current_usd_rate_value': rate_obj.rate if rate_obj else 0,
        'current_usd_rate_display': rate_obj.rate_display if rate_obj else '0,00',
        'current_usd_rate_date': rate_obj.rate_date.strftime('%d/%m/%Y') if rate_obj else '',
        'current_usd_rate_source': rate_obj.source if rate_obj else 'BCV',
    }
