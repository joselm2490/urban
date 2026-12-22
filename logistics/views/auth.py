from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, views as auth_views
from django.shortcuts import redirect
from django.utils.decorators import method_decorator
from logistics.decorators import ratelimit
from logistics.forms import CustomAuthenticationForm
from logistics.models import Branch, Organization, Shipment, User
from logistics.services.data_hygiene import ensure_data_hygiene_once


DEMO_ROLE_USERS = {
    'super_admin': 'superadmin',
    'company_admin': 'admin_express',
    'dispatcher': 'operador_express',
    'warehouse': 'deposito_ccs1',
    'driver': 'repartidor_express',
    'rapido_admin': 'admin_rapido',
}


def _build_demo_branch_slides():
    """
    Build per-branch quick-autofill slides for /login/:
    - Principal (Hub) comes first and is the ONLY slide with the single global 'Administrador' button.
    - Every branch (Sucursales Propias & Sucursales Afiliadas) has:
      Gerente 1, Gerente 2 | Taquilla 1, Taquilla 2 | Repartidor 1, Repartidor 2.
    """
    net_orgs = Organization.objects.filter(active=True, organization_type='urban_network')
    if not net_orgs.exists():
        net_orgs = Organization.objects.filter(active=True)

    level_rank = {'principal': 0, 'primary': 1, 'secondary': 2}
    branches = sorted(
        list(Branch.all_objects.filter(active=True, tenant__in=net_orgs)),
        key=lambda b: (level_rank.get(b.branch_level, 9), b.region, b.city, b.id),
    )

    priority_first = {'admin_express', 'operador_express', 'repartidor_express'}

    def _sort_users(users_list):
        return sorted(
            users_list,
            key=lambda u: (0 if u.username in priority_first else 1, u.username),
        )

    # Batch-fetch active staff to avoid 36 separate queries on /login/
    staff_by_branch = {}
    for u in User.objects.filter(branch__in=branches, is_active=True):
        staff_by_branch.setdefault(u.branch_id, []).append(u)

    slides = []
    for idx, b in enumerate(branches):
        staff = staff_by_branch.get(b.id, [])
        managers = _sort_users([u for u in staff if u.role == 'company_admin'])[:2]
        dispatchers = _sort_users([u for u in staff if u.role == 'dispatcher'])[:2]
        warehouses = _sort_users([u for u in staff if u.role == 'warehouse'])[:2]
        drivers = _sort_users([u for u in staff if u.role == 'driver'])[:2]
        is_principal = bool(b.branch_level == 'principal' or b.is_hub or idx == 0)

        if is_principal:
            badge = 'PRINCIPAL • ACOPIO'
        elif b.branch_level == 'primary':
            badge = 'PRIMARIA • ACOPIO (AFIL.)' if b.is_franchise else 'PRIMARIA • ACOPIO'
        else:
            badge = 'SECUNDARIA (AFIL.)' if b.is_franchise else 'SECUNDARIA'

        slides.append({
            'id': b.id,
            'code': b.code,
            'city': b.city,
            'state': b.state,
            'name': b.name,
            'branch_level': b.branch_level,
            'is_collection_center': b.is_collection_center,
            'region': b.region,
            'region_display': b.get_region_display(),
            'is_principal': is_principal,
            'is_franchise': b.is_franchise,
            'badge': badge,
            'title': f"PRINCIPAL • {b.city}" if is_principal else b.city,
            'admin_user': None,
            'managers': [
                {'label': 'Gerente' if len(managers) == 1 else f"Gerente {i + 1}", 'username': u.username, 'name': u.display_name}
                for i, u in enumerate(managers)
            ],
            'dispatchers': [
                {'label': 'Taquilla' if len(dispatchers) == 1 else f"Taquilla {i + 1}", 'username': u.username, 'name': u.display_name}
                for i, u in enumerate(dispatchers)
            ],
            'warehouses': [
                {'label': 'Depositario' if len(warehouses) == 1 else f"Depositario {i + 1}", 'username': u.username, 'name': u.display_name}
                for i, u in enumerate(warehouses)
            ],
            'drivers': [
                {'label': 'Repartidor' if len(drivers) == 1 else f"Repartidor {i + 1}", 'username': u.username, 'name': u.display_name}
                for i, u in enumerate(drivers)
            ],
        })
    return slides


@method_decorator(ratelimit(key_prefix='login', limit=15, period=60, methods=('POST',)), name='post')
class CustomLoginView(auth_views.LoginView):
    template_name = 'login.html'
    form_class = CustomAuthenticationForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        ensure_data_hygiene_once()
        context = super().get_context_data(**kwargs)
        demo_shipment = Shipment.all_objects.filter(status__in=['in_transit', 'at_relay_branch', 'out_for_delivery']).order_by('id').first()
        if not demo_shipment:
            demo_shipment = Shipment.all_objects.order_by('id').first()
        context['demo_tracking_code'] = demo_shipment.tracking_code if demo_shipment else 'EXP-00001'
        context['demo_branch_slides'] = _build_demo_branch_slides()
        return context


@ratelimit(key_prefix='demo_login', limit=20, period=60, methods=('GET', 'POST'))
def demo_quick_login_view(request, role_key):
    """1-Click Role Login for portfolio demo evaluation."""
    if not getattr(settings, 'DEMO_MODE', True):
        messages.error(request, 'El acceso rápido de demostración está deshabilitado.')
        return redirect('login')

    username = DEMO_ROLE_USERS.get(role_key)
    if not username:
        messages.error(request, 'Rol de demostración inválido.')
        return redirect('login')

    user = User.objects.select_related('tenant').filter(username=username, is_active=True).first()
    if not user:
        messages.warning(request, 'Los datos demo aún no han sido inicializados.')
        return redirect('login')

    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    if user.is_super_admin:
        request.session.pop('active_tenant_id', None)
    elif user.tenant_id:
        request.session['active_tenant_id'] = user.tenant_id

    messages.success(request, f"Sesión iniciada como {user.display_name} ({user.role_display}).")
    if user.role == 'driver':
        return redirect('logistics:driver_dashboard')
    return redirect('logistics:dashboard')
