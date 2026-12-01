from pathlib import Path
from django.shortcuts import redirect
from django.contrib import messages
from django.http import JsonResponse, HttpResponse, HttpResponseNotFound
from django.conf import settings


STATIC_ASSET_EXTENSIONS = (
    '.ico', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp',
    '.woff', '.woff2', '.ttf', '.eot', '.css', '.js', '.map',
    '.json', '.xml', '.txt', '.webmanifest',
)

NON_REDIRECT_PROBE_PATHS = (
    '/favicon.ico', '/robots.txt', '/sitemap.xml', '/manifest.json', '/sw.js',
)


def custom_csrf_failure(request, reason=""):
    if request.user.is_authenticated:
        messages.info(request, "Su sesión ya se encuentra activa. Redirigiendo al panel principal.")
        return redirect('logistics:dashboard')
    messages.error(request, "Su sesión ha expirado o la solicitud es inválida. Intente nuevamente.")
    return redirect('login')


def favicon_view(request):
    favicon_path = Path(settings.BASE_DIR) / 'logistics' / 'static' / 'favicon.svg'
    if favicon_path.is_file():
        response = HttpResponse(favicon_path.read_bytes(), content_type='image/svg+xml')
        response['Cache-Control'] = 'public, max-age=86400'
        return response
    return HttpResponse(status=204)


def custom_page_not_found_view(request, exception=None, *args, **kwargs):
    path = request.path_info or request.path or ''
    lower_path = path.lower()

    static_url = getattr(settings, 'STATIC_URL', '/static/')
    media_url = getattr(settings, 'MEDIA_URL', '/media/')
    fetch_dest = (request.headers.get('sec-fetch-dest') or '').lower()
    is_non_document_fetch = bool(fetch_dest) and fetch_dest not in ('document', 'iframe', 'frame')
    is_probe_or_asset = (
        lower_path in NON_REDIRECT_PROBE_PATHS
        or lower_path.startswith('/.well-known/')
        or lower_path.endswith(STATIC_ASSET_EXTENSIONS)
    )
    if path.startswith(static_url) or (media_url and path.startswith(media_url)) or is_probe_or_asset or is_non_document_fetch:
        return HttpResponseNotFound("Archivo no encontrado.", content_type="text/plain")

    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'
    accept_header = request.headers.get('accept', '')
    wants_json = 'application/json' in accept_header and 'text/html' not in accept_header
    if path.startswith('/api/') or is_ajax or wants_json:
        return JsonResponse({
            'success': False,
            'error': 'Ruta o recurso no encontrado.',
            'status': 404,
        }, status=404)

    return redirect('/')
