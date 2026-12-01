from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, views as auth_views
from django.shortcuts import redirect
from logistics.forms import CustomAuthenticationForm
from logistics.models import User, Shipment


DEMO_ROLE_USERS = {
    'super_admin': 'superadmin',
    'company_admin': 'admin_express',
    'dispatcher': 'operador_express',
    'driver': 'repartidor_express',
    'rapido_admin': 'admin_rapido',
}


class CustomLoginView(auth_views.LoginView):
    template_name = 'login.html'
    form_class = CustomAuthenticationForm
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        demo_shipment = Shipment.all_objects.filter(status__in=['in_transit', 'out_for_delivery']).order_by('id').first()
        if not demo_shipment:
            demo_shipment = Shipment.all_objects.order_by('id').first()
        context['demo_tracking_code'] = demo_shipment.tracking_code if demo_shipment else 'EXP-00001'
        return context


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
