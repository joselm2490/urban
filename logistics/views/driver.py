import json
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from logistics.utils.geo import GeoPoint as Point
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import DeliveryRoute, DispatchManifest, RouteStop, Shipment, ShipmentEvent
from logistics.services.custody import (
    driver_confirm_manifest_departure,
    driver_report_branch_arrival,
    driver_report_manifest_arrival,
)
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2


@login_required
@tenant_required
@requires_functionality('access_driver_app')
def driver_dashboard_view(request):
    """Simplified mobile-first delivery & inter-branch leg dashboard for drivers."""
    user = request.user
    # Batch Dispatch Manifests assigned to this driver (pre-trip checklist, in-transit, awaiting depositario, completed)
    manifests_qs = (
        DispatchManifest.objects.select_related('from_branch', 'to_branch', 'driver', 'vehicle', 'created_by', 'received_by')
        .prefetch_related('legs__shipment__destination_branch', 'legs__shipment__pieces')
    )
    if user.role == 'driver':
        manifests_qs = manifests_qs.filter(driver=user)
    active_manifests = list(
        manifests_qs.filter(status__in=['pending_driver_check', 'in_transit', 'driver_arrived']).order_by('-create_date')[:15]
    )
    completed_manifests = list(
        manifests_qs.filter(status__in=['completed', 'completed_with_issues']).order_by('-received_at', '-write_date')[:10]
    )
    manifest_shipment_ids = {
        leg.shipment_id
        for m in active_manifests
        for leg in m.legs.all()
    }

    routes_qs = DeliveryRoute.objects.select_related('origin_branch', 'vehicle', 'driver').prefetch_related(
        'stops__shipment__destination_branch',
        'stops__shipment__target_branch',
        'stops__shipment__legs__from_branch',
        'stops__shipment__legs__to_branch',
    ).filter(status__in=['planned', 'optimized', 'in_progress'])

    if user.role == 'driver':
        routes_qs = routes_qs.filter(driver=user)

    active_route = routes_qs.order_by('-route_date', '-id').first()
    raw_stops = list(active_route.stops.all().order_by('sequence_order')) if active_route else []
    done_statuses = ('at_relay_branch', 'at_destination_branch', 'delivered', 'cancelled', 'returned_to_origin')
    stops = [
        st for st in raw_stops
        if st.shipment_id not in manifest_shipment_ids
        and not st.completed
        and st.shipment.status not in done_statuses
    ]
    if active_route and not active_manifests and not stops:
        active_route = None
        raw_stops = []

    route_shipment_ids = {s.shipment_id for s in raw_stops} | manifest_shipment_ids
    direct_shipments_qs = (
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'target_branch')
        .prefetch_related('legs__from_branch', 'legs__to_branch')
        .filter(status__in=['assigned', 'in_transit', 'out_for_delivery', 'damaged_return'])
        .exclude(id__in=route_shipment_ids)
    )
    if user.role == 'driver':
        direct_shipments_qs = direct_shipments_qs.filter(assigned_driver=user)
    direct_shipments = list(direct_shipments_qs[:25])

    for s in direct_shipments:
        s.requires_warehouse_signoff = bool(
            s.delivery_modality == 'pickup_office' or s.target_branch_id or s.destination_branch_id
        )
    for st in stops:
        st.shipment.requires_warehouse_signoff = bool(
            st.shipment.delivery_modality == 'pickup_office'
            or st.shipment.target_branch_id
            or st.shipment.destination_branch_id
        )

    delivered_today = Shipment.objects.filter(
        status='delivered',
        delivered_at__date=timezone.localdate(),
    )
    if user.role == 'driver':
        delivered_today = delivered_today.filter(assigned_driver=user)

    stops_json = [
        {
            'id': st.id,
            'shipment_id': st.shipment_id,
            'order': st.sequence_order,
            'tracking_code': st.shipment.tracking_code,
            'recipient': st.target_branch.name if st.target_branch else st.shipment.recipient_name,
            'phone': '' if st.target_branch else st.shipment.recipient_phone,
            'address': st.target_branch.address if st.target_branch else st.shipment.destination_address,
            'lat': st.target_branch.latitude if st.target_branch else st.shipment.destination_lat,
            'lng': st.target_branch.longitude if st.target_branch else st.shipment.destination_lng,
            'completed': st.completed or st.shipment.status == 'delivered',
            'is_relay_stop': bool(
                st.target_branch_id
                and st.shipment.destination_branch_id
                and st.target_branch_id != st.shipment.destination_branch_id
            ),
        }
        for st in raw_stops
    ]

    origin_b = (
        (active_route.origin_branch if active_route else None)
        or (active_manifests[0].from_branch if active_manifests else None)
    )
    final_dest_map = {}
    for st in raw_stops:
        db = st.shipment.destination_branch
        if db and db.latitude is not None and db.longitude is not None:
            if not st.target_branch_id or st.target_branch_id != db.id:
                final_dest_map[db.id] = {
                    'name': db.name,
                    'code': db.code,
                    'city': db.city,
                    'lat': db.latitude,
                    'lng': db.longitude,
                }
    driver_map_meta = {
        'origin': {
            'name': origin_b.name,
            'code': origin_b.code,
            'city': origin_b.city,
            'lat': origin_b.latitude,
            'lng': origin_b.longitude,
        } if (origin_b and origin_b.latitude is not None and origin_b.longitude is not None) else None,
        'final_destinations': list(final_dest_map.values()),
    }

    pending_stops = sum(1 for st in stops if not st.completed and st.shipment.status != 'delivered')
    pending_manifest_legs = sum(m.legs.count() for m in active_manifests)

    from logistics.models import Vehicle
    assigned_vehicle = (
        (active_manifests[0].vehicle if active_manifests and active_manifests[0].vehicle else None)
        or (active_route.vehicle if active_route and active_route.vehicle else None)
        or Vehicle.objects.filter(assigned_driver=user, active=True).first()
    )
    active_tab = (request.GET.get('tab') or 'active').strip()
    if active_tab not in ('active', 'history'):
        active_tab = 'active'

    return render(request, 'driver/driver_dashboard.html', {
        'active_tab': active_tab,
        'assigned_vehicle': assigned_vehicle,
        'active_route': active_route,
        'stops': stops,
        'stops_json': stops_json,
        'driver_map_meta': driver_map_meta,
        'route_coords': active_route.get_route_coords_latlng() if active_route else [],
        'direct_shipments': direct_shipments,
        'active_manifests': active_manifests,
        'completed_manifests': completed_manifests,
        'delivered_today_count': delivered_today.count() + len(completed_manifests),
        'pending_stops_count': pending_manifest_legs + pending_stops + len(direct_shipments),
    })


@login_required
@tenant_required
@requires_functionality('access_driver_app')
def driver_report_arrival_view(request, pk):
    """
    Driver reports arrival at the target branch's dock.
    NEVER marks the package received/delivered — custody remains on the driver
    until a Depositario of that branch inspects physical condition and signs off.
    """
    if request.method != 'POST':
        return redirect('logistics:driver_dashboard')

    shipment = get_object_or_404(
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'target_branch', 'assigned_driver', 'assigned_vehicle'),
        pk=pk,
    )
    note = (request.POST.get('note') or '').strip()
    try:
        leg = driver_report_branch_arrival(shipment=shipment, driver_user=request.user, note=note)
        messages.warning(
            request,
            f"Llegada en andén de {leg.to_branch.name} notificada para {shipment.tracking_code}. "
            f"IMPORTANTE: El paquete sigue bajo tu responsabilidad hasta que el Depositario de {leg.to_branch.name} "
            f"revise su estado físico y firme la recepción.",
        )
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)
    return redirect('logistics:driver_dashboard')


def driver_pwa_manifest_view(request):
    """Serve Web App Manifest so drivers can install the Driver Console as a PWA."""
    manifest = {
        'name': 'UrbiKargo Conductor',
        'short_name': 'UrbiDriver',
        'start_url': '/driver/',
        'scope': '/driver/',
        'display': 'standalone',
        'background_color': '#141517',
        'theme_color': '#FF4D00',
        'icons': [
            {'src': '/static/favicon.svg', 'sizes': 'any', 'type': 'image/svg+xml'},
        ],
    }
    return JsonResponse(manifest, content_type='application/manifest+json')


def driver_pwa_sw_view(request):
    """Serve lightweight Service Worker for Driver PWA shell caching."""
    sw_js = """
const CACHE_NAME = 'urbidriver-v1';
const SHELL_URLS = ['/driver/', '/static/favicon.svg'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_URLS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.pathname.startsWith('/driver/') || url.pathname.startsWith('/static/')) {
    event.respondWith(
      fetch(event.request)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, copy)).catch(() => {});
          return res;
        })
        .catch(() => caches.match(event.request))
    );
  }
});
""".strip()
    resp = HttpResponse(sw_js, content_type='application/javascript')
    resp['Service-Worker-Allowed'] = '/driver/'
    return resp


@login_required
@tenant_required
@requires_functionality('confirm_delivery')
def api_driver_confirm_delivery(request, pk):
    """
    Confirm direct door-to-door delivery with digital signature and/or proof photo.
    STRICT SECURITY RULE: Inter-branch / office-pickup parcels CANNOT be marked delivered by a driver;
    they MUST be received & inspected by the target branch's Warehouse Custodian (`Depositario`).
    """
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    shipment = get_object_or_404(Shipment, pk=pk)

    if shipment.delivery_modality == 'pickup_office' or shipment.target_branch_id or shipment.destination_branch_id:
        return JsonResponse({
            'success': False,
            'error': (
                'Seguridad de trazabilidad: un conductor no puede marcar como recibido ni entregado un paquete '
                'dirigido a una sucursal. Debe ser revisado y recibido por el Depositario de la sucursal destino.'
            ),
        }, status=403)

    received_by = (request.POST.get('received_by_name') or '').strip() or shipment.recipient_name
    notes = (request.POST.get('delivery_notes') or '').strip()
    signature_data = (request.POST.get('signature_data') or '').strip()
    proof_photo = request.FILES.get('proof_photo')

    if not signature_data and not proof_photo:
        return JsonResponse({
            'success': False,
            'error': 'Debes capturar la firma digital o adjuntar una foto de respaldo para confirmar la entrega.',
        }, status=400)

    with transaction.atomic():
        now = timezone.now()
        shipment.status = 'delivered'
        shipment.delivered_at = now
        shipment.delivered_by = request.user
        shipment.received_by_name = received_by
        shipment.delivery_notes = notes
        shipment.remaining_distance_km = Decimal('0.00')
        shipment.remaining_eta_min = 0
        if shipment.destination_location:
            shipment.current_location = shipment.destination_location
        if signature_data.startswith('data:image/'):
            shipment.signature_data = signature_data
        if proof_photo:
            shipment.proof_photo = proof_photo
        shipment.history_log = append_history_log(
            shipment.history_log,
            f"Entrega puerta a puerta confirmada por repartidor. Recibido por: {received_by}",
            request.user,
        )
        shipment.save()

        ShipmentEvent.objects.create(
            tenant=request.tenant,
            shipment=shipment,
            status='delivered',
            title='Paquete entregado exitosamente',
            description=f"Recibido por {received_by}. {notes}".strip(),
            location=shipment.destination_location,
            location_label=shipment.destination_address,
        )

        for stop in RouteStop.objects.select_related('route').filter(shipment=shipment, completed=False):
            stop.completed = True
            stop.completed_at = now
            stop.save(update_fields=['completed', 'completed_at', 'write_date'])
            route = stop.route
            if not route.stops.filter(completed=False).exists():
                route.status = 'completed'
                route.save(update_fields=['status', 'write_date'])
                if route.vehicle:
                    route.vehicle.status = 'available'
                    route.save(update_fields=['status', 'write_date'])

    return JsonResponse({
        'success': True,
        'tracking_code': shipment.tracking_code,
        'message': f"Entrega de {shipment.tracking_code} confirmada exitosamente.",
    })


@login_required
@tenant_required
@requires_functionality('confirm_delivery')
def api_driver_update_position(request, pk):
    """Push real-time GPS position from driver's device, updating PostGIS and SSE listeners."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    shipment = get_object_or_404(Shipment, pk=pk)
    try:
        body = json.loads(request.body)
        lat = float(body['lat'])
        lng = float(body['lng'])
        remaining_km = q2(body.get('remaining_km', shipment.remaining_distance_km))
        remaining_eta = max(0, int(body.get('remaining_eta_min', shipment.remaining_eta_min)))
    except Exception:
        return JsonResponse({'success': False, 'error': 'Coordenadas inválidas.'}, status=400)

    point = Point(lng, lat, srid=4326)
    shipment.current_location = point
    shipment.remaining_distance_km = remaining_km
    shipment.remaining_eta_min = remaining_eta
    if shipment.status in ('created', 'assigned'):
        shipment.status = 'out_for_delivery'
    shipment.save(update_fields=['current_location', 'remaining_distance_km', 'remaining_eta_min', 'status', 'write_date'])

    if shipment.assigned_vehicle:
        shipment.assigned_vehicle.update_location(lat, lng)

    return JsonResponse({'success': True, 'lat': lat, 'lng': lng})


@login_required
@tenant_required
@requires_functionality('access_driver_app')
def driver_confirm_manifest_view(request, pk):
    """POST: Driver checks every package inside the vehicle and formally starts the manifest trip."""
    if request.method != 'POST':
        return redirect('logistics:driver_dashboard')
    manifest = get_object_or_404(DispatchManifest.objects.select_related('from_branch', 'to_branch', 'driver'), pk=pk)
    checked_leg_ids = request.POST.getlist('checked_leg_ids')
    note = (request.POST.get('driver_notes') or '').strip()
    try:
        driver_confirm_manifest_departure(
            manifest=manifest,
            driver_user=request.user,
            checked_leg_ids=checked_leg_ids,
            note=note,
        )
        messages.success(
            request,
            f"Carga confirmada en vehículo para Manifiesto {manifest.code}. "
            f"¡Buen viaje hacia {manifest.to_branch.name}!",
        )
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)
    return redirect('logistics:driver_dashboard')


def driver_pwa_manifest_view(request):
    """Serve Web App Manifest so drivers can install the Driver Console as a PWA."""
    manifest = {
        'name': 'UrbiKargo Conductor',
        'short_name': 'UrbiDriver',
        'start_url': '/driver/',
        'scope': '/driver/',
        'display': 'standalone',
        'background_color': '#141517',
        'theme_color': '#FF4D00',
        'icons': [
            {'src': '/static/favicon.svg', 'sizes': 'any', 'type': 'image/svg+xml'},
        ],
    }
    return JsonResponse(manifest, content_type='application/manifest+json')


def driver_pwa_sw_view(request):
    """Serve lightweight Service Worker for Driver PWA shell caching."""
    sw_js = """
const CACHE_NAME = 'urbidriver-v1';
const SHELL_URLS = ['/driver/', '/static/favicon.svg'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_URLS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.pathname.startsWith('/driver/') || url.pathname.startsWith('/static/')) {
    event.respondWith(
      fetch(event.request)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, copy)).catch(() => {});
          return res;
        })
        .catch(() => caches.match(event.request))
    );
  }
});
""".strip()
    resp = HttpResponse(sw_js, content_type='application/javascript')
    resp['Service-Worker-Allowed'] = '/driver/'
    return resp


@login_required
@tenant_required
@requires_functionality('access_driver_app')
def driver_arrive_manifest_view(request, pk):
    """POST: Driver reports arrival of the manifest at the destination branch dock (pending Depositario check)."""
    if request.method != 'POST':
        return redirect('logistics:driver_dashboard')
    manifest = get_object_or_404(DispatchManifest.objects.select_related('from_branch', 'to_branch', 'driver'), pk=pk)
    note = (request.POST.get('driver_notes') or '').strip()
    try:
        driver_report_manifest_arrival(
            manifest=manifest,
            driver_user=request.user,
            note=note,
        )
        messages.info(
            request,
            f"Llegada de Manifiesto {manifest.code} reportada en andén de {manifest.to_branch.name}. "
            f"Tu obligación quedará cumplida cuando el Depositario verifique y firme la lista.",
        )
    except (ValidationError, PermissionDenied) as exc:
        msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
        messages.error(request, msg)
    return redirect('logistics:driver_dashboard')


def driver_pwa_manifest_view(request):
    """Serve Web App Manifest so drivers can install the Driver Console as a PWA."""
    manifest = {
        'name': 'UrbiKargo Conductor',
        'short_name': 'UrbiDriver',
        'start_url': '/driver/',
        'scope': '/driver/',
        'display': 'standalone',
        'background_color': '#141517',
        'theme_color': '#FF4D00',
        'icons': [
            {'src': '/static/favicon.svg', 'sizes': 'any', 'type': 'image/svg+xml'},
        ],
    }
    return JsonResponse(manifest, content_type='application/manifest+json')


def driver_pwa_sw_view(request):
    """Serve lightweight Service Worker for Driver PWA shell caching."""
    sw_js = """
const CACHE_NAME = 'urbidriver-v1';
const SHELL_URLS = ['/driver/', '/static/favicon.svg'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL_URLS).catch(() => {}))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const url = new URL(event.request.url);
  if (url.pathname.startsWith('/driver/') || url.pathname.startsWith('/static/')) {
    event.respondWith(
      fetch(event.request)
        .then((res) => {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, copy)).catch(() => {});
          return res;
        })
        .catch(() => caches.match(event.request))
    );
  }
});
""".strip()
    resp = HttpResponse(sw_js, content_type='application/javascript')
    resp['Service-Worker-Allowed'] = '/driver/'
    return resp
