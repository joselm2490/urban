import threading
from contextlib import contextmanager
from django.shortcuts import redirect
from django.contrib import messages
from django.contrib.auth import logout

_thread_locals = threading.local()


def get_current_user():
    user = getattr(_thread_locals, 'user', None)
    if user and getattr(user, 'is_authenticated', False):
        return user
    return None


def set_current_user(user):
    _thread_locals.user = user


def get_current_tenant():
    return getattr(_thread_locals, 'tenant', None)


def set_current_tenant(tenant):
    _thread_locals.tenant = tenant


@contextmanager
def tenant_context(tenant, user=None):
    """Context manager to safely scope ORM queries to a specific tenant."""
    prev_tenant = get_current_tenant()
    prev_user = get_current_user()
    set_current_tenant(tenant)
    if user is not None:
        set_current_user(user)
    try:
        yield
    finally:
        set_current_tenant(prev_tenant)
        set_current_user(prev_user)


class TenantMiddleware:
    """
    Core Multi-Tenant & Security Middleware:
    1. Binds current authenticated user and active Organization (tenant) into thread-locals.
    2. Allows Super Admin to switch active tenant preview via session['active_tenant_id'].
    3. Blocks access for deactivated tenant accounts.
    4. Protects SaaS-only routes (/saas/*) and company-admin routes.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        set_current_user(getattr(request, 'user', None))
        set_current_tenant(None)
        request.tenant = None
        try:
            return self._process_request(request)
        finally:
            set_current_user(None)
            set_current_tenant(None)

    def _process_request(self, request):
        user = getattr(request, 'user', None)
        path = request.path or ''

        is_static = path.startswith('/static/') or path.startswith('/media/')
        is_public = (
            path.startswith('/track')
            or path.startswith('/api/track')
            or path.startswith('/cotizador')
            or path.startswith('/oficinas')
            or path.startswith('/api/public')
            or path.startswith('/login')
            or path.startswith('/logout')
            or path.startswith('/favicon')
        )

        if user and user.is_authenticated and not is_static:
            from logistics.models.tenant import Organization

            # Resolve active tenant
            tenant = None
            if user.is_super_admin:
                active_tid = request.session.get('active_tenant_id')
                if active_tid:
                    tenant = Organization.objects.filter(pk=active_tid).first()
                    if not tenant:
                        request.session.pop('active_tenant_id', None)
            else:
                tenant = user.tenant
                if tenant and not tenant.active and not is_public:
                    logout(request)
                    messages.error(request, 'Su empresa se encuentra suspendida. Contacte al soporte del SaaS.')
                    return redirect('login')

            request.tenant = tenant
            set_current_tenant(tenant)

            # Restrict SaaS global routes strictly to Super Admin
            if path.startswith('/saas/') and not user.is_super_admin:
                messages.error(request, 'No tienes permisos para acceder a la administración global del SaaS.')
                return redirect('logistics:dashboard')

            # Restrict company configuration routes to Company Admin or Super Admin
            # (Allow dispatchers to operate per-branch workspace endpoints under /branches/<id>/panel|receive|dispatch|deliver|drivers|vehicles)
            is_branch_ops = (
                path.startswith('/branches/')
                and any(seg in path for seg in ('/panel/', '/receive/', '/dispatch/', '/deliver/', '/drivers/', '/vehicles/'))
            )
            admin_paths = ('/branches/', '/tariffs/', '/vehicles/', '/users/')
            if not is_branch_ops and any(path.startswith(p) for p in admin_paths):
                if not (user.is_super_admin or user.role == 'company_admin'):
                    messages.error(request, 'No tienes permisos para acceder a la configuración de la empresa.')
                    return redirect('logistics:dashboard')

        return self.get_response(request)
