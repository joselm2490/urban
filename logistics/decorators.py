import time
from functools import wraps
from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import redirect


def _is_ajax_or_api(request):
    return (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or request.path.startswith('/api/')
        or request.content_type == 'application/json'
    )


def requires_role(*allowed_roles, allow_super_admin=True):
    """Restrict view access to specific logistics user roles."""
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                return redirect('login')
            if allow_super_admin and user.is_super_admin:
                return view_func(request, *args, **kwargs)
            if user.role in allowed_roles:
                return view_func(request, *args, **kwargs)
            if _is_ajax_or_api(request):
                return JsonResponse({'success': False, 'error': 'No tienes permisos para realizar esta acción.'}, status=403)
            messages.error(request, 'No tienes permisos para acceder a este módulo.')
            return redirect('logistics:dashboard')
        return _wrapped
    return decorator


def tenant_required(view_func):
    """Ensure an active Organization (tenant) context is selected before accessing tenant operations."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect('login')
        if not getattr(request, 'tenant', None):
            if _is_ajax_or_api(request):
                return JsonResponse({'success': False, 'error': 'Debe seleccionar una empresa activa para operar.'}, status=400)
            messages.warning(request, 'Selecciona una empresa activa en el panel SaaS para operar este módulo.')
            return redirect('logistics:saas_tenants')
        return view_func(request, *args, **kwargs)
    return _wrapped


def requires_functionality(codename, strict=False, allow_superuser=True):
    """Granular functionality guard mirroring municipal-management."""
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_authenticated:
                return redirect('login')
            if allow_superuser and user.is_super_admin:
                return view_func(request, *args, **kwargs)
            if not strict and user.role == 'company_admin':
                return view_func(request, *args, **kwargs)
            if isinstance(codename, (list, tuple, set)):
                has_perm = user.functionalities.filter(codename__in=codename).exists()
            else:
                has_perm = user.functionalities.filter(codename=codename).exists()
            if has_perm:
                return view_func(request, *args, **kwargs)
            if _is_ajax_or_api(request):
                return JsonResponse({'success': False, 'error': 'No tienes la funcionalidad requerida.'}, status=403)
            messages.error(request, 'No tienes la funcionalidad requerida para acceder a este módulo.')
            return redirect('logistics:dashboard')
        return _wrapped
    return decorator


def ratelimit(key_prefix, limit=30, period=60, methods=('POST',)):
    """Working cache-backed rate limiter configurable via RATELIMIT_ENABLED."""
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not getattr(settings, 'RATELIMIT_ENABLED', True):
                return view_func(request, *args, **kwargs)
            if methods and request.method not in methods:
                return view_func(request, *args, **kwargs)

            effective_limit = limit * 3 if settings.DEBUG else limit
            xff = request.META.get('HTTP_X_FORWARDED_FOR')
            ip = xff.split(',')[0].strip() if xff else request.META.get('REMOTE_ADDR', '127.0.0.1')
            cache_key = f"urban:ratelimit:{key_prefix}:{ip}"

            now = time.time()
            timestamps = [t for t in cache.get(cache_key, []) if now - t < period]
            if len(timestamps) >= effective_limit:
                if _is_ajax_or_api(request):
                    return JsonResponse({'success': False, 'error': 'Límite de solicitudes excedido. Intente más tarde.'}, status=429)
                messages.error(request, 'Has excedido el límite de solicitudes. Intenta en unos segundos.')
                return redirect(request.path)

            timestamps.append(now)
            cache.set(cache_key, timestamps, timeout=period)
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator
