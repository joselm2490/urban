import json
from decimal import Decimal
from logistics.utils.geo import GeoPoint as Point
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from logistics.decorators import ratelimit
from logistics.models import Shipment, ShipmentEvent
from logistics.services.tracking_sse import (
    get_shipment_relay_points,
    get_shipment_route_coords_through_relays,
    serialize_shipment_tracking,
    shipment_sse_stream,
)
from logistics.utils.decimal_utils import q2


@ratelimit(key_prefix='public_track_search', limit=30, period=60, methods=('GET', 'POST'))
def public_tracking_search_view(request):
    """
    ZOOMTrack-inspired Public Tracking Portal (no login required).
    Supports searching by Tracking Code (N° de Guía), Commercial Reference, or Sender/Recipient ID (Cédula/RIF),
    with National active scope and International marked as 'Próximamente'.
    """
    query = (request.GET.get('code') or request.GET.get('q') or '').strip()
    search_type = (request.GET.get('search_type') or 'tracking_code').strip()
    scope = (request.GET.get('scope') or 'national').strip()

    matched_shipments = []
    not_found_query = ''

    if query:
        if search_type == 'tracking_code':
            exact = Shipment.all_objects.filter(tracking_code__iexact=query).first()
            if exact:
                return redirect('logistics:public_tracking_detail', tracking_code=exact.tracking_code)
            matched_shipments = list(
                Shipment.all_objects.select_related('tenant').filter(tracking_code__icontains=query)[:10]
            )
        elif search_type == 'reference':
            matched_shipments = list(
                Shipment.all_objects.select_related('tenant').filter(
                    Q(external_reference__icontains=query) | Q(tracking_code__icontains=query)
                )[:10]
            )
        elif search_type == 'document':
            clean_doc = query.replace('-', '').replace(' ', '').upper()
            matched_shipments = list(
                Shipment.all_objects.select_related('tenant').filter(
                    Q(sender_document__icontains=query)
                    | Q(recipient_document__icontains=query)
                    | Q(sender_document__icontains=clean_doc)
                    | Q(recipient_document__icontains=clean_doc)
                )[:15]
            )

        if len(matched_shipments) == 1:
            return redirect('logistics:public_tracking_detail', tracking_code=matched_shipments[0].tracking_code)
        if not matched_shipments:
            not_found_query = query

    sample_shipments = list(
        Shipment.all_objects.select_related('tenant').order_by('id')[:6]
    )
    return render(request, 'tracking/public_search.html', {
        'query': query,
        'search_type': search_type,
        'scope': scope,
        'matched_shipments': matched_shipments,
        'not_found_code': not_found_query,
        'sample_shipments': sample_shipments,
    })


def public_tracking_detail_view(request, tracking_code):
    """Public live tracking page with Leaflet map, SSE updates, ETA, and demo truck simulator."""
    shipment = (
        Shipment.all_objects.select_related(
            'tenant', 'assigned_driver', 'assigned_vehicle', 'origin_branch', 'destination_branch'
        )
        .prefetch_related('events')
        .filter(tracking_code__iexact=tracking_code.strip())
        .first()
    )
    if not shipment:
        return render(request, 'tracking/public_search.html', {
            'not_found_code': tracking_code,
            'sample_shipments': list(Shipment.all_objects.select_related('tenant').order_by('id')[:6]),
        }, status=404)

    initial_payload = serialize_shipment_tracking(shipment)
    return render(request, 'tracking/public_detail.html', {
        'shipment': shipment,
        'tenant': shipment.tenant,
        'initial_payload': initial_payload,
    })


@ratelimit(key_prefix='public_track_snap', limit=60, period=60, methods=('GET',))
def api_tracking_snapshot(request, tracking_code):
    shipment = get_object_or_404(
        Shipment.all_objects.select_related('tenant', 'assigned_driver', 'assigned_vehicle', 'origin_branch', 'destination_branch').prefetch_related('events', 'legs'),
        tracking_code__iexact=tracking_code.strip(),
    )
    return JsonResponse({'success': True, 'data': serialize_shipment_tracking(shipment)})


def api_tracking_sse(request, tracking_code):
    """Native Django Server-Sent Events (SSE) stream for live map & status updates."""
    response = StreamingHttpResponse(
        shipment_sse_stream(tracking_code.strip()),
        content_type='text/event-stream',
    )
    response['Cache-Control'] = 'no-cache'
    response['X-Accel-Buffering'] = 'no'
    return response


@ratelimit(key_prefix='sim_step', limit=120, period=60, methods=('POST',))
def api_tracking_simulate_step(request, tracking_code):
    """Live Demo Simulator moving the truck along the OSRM polyline and pushing updates via PostGIS/SSE."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    shipment = get_object_or_404(
        Shipment.all_objects.select_related('tenant', 'assigned_vehicle', 'origin_branch', 'destination_branch'),
        tracking_code__iexact=tracking_code.strip(),
    )
    body = json.loads(request.body) if request.body else {}
    action = body.get('action', 'step')

    relay_points = get_shipment_relay_points(shipment)
    coords = get_shipment_route_coords_through_relays(shipment, relay_points=relay_points)
    if len(coords) < 2:
        return JsonResponse({'success': False, 'error': 'Este envío no posee una ruta trazada.'}, status=400)

    if action == 'reset':
        with transaction.atomic():
            start_lat, start_lng = coords[0]
            shipment.status = 'in_transit'
            shipment.current_location = Point(start_lng, start_lat, srid=4326)
            shipment.remaining_distance_km = shipment.distance_km
            shipment.remaining_eta_min = shipment.estimated_duration_min
            shipment.delivered_at = None
            shipment.save()
            ShipmentEvent.all_objects.create(
                tenant=shipment.tenant,
                shipment=shipment,
                status='in_transit',
                title='Simulación reiniciada desde origen',
                description='Vehículo posicionado en la oficina de origen para demostración en vivo.',
                location=shipment.current_location,
                location_label=shipment.origin_address,
            )
        return JsonResponse({'success': True, 'data': serialize_shipment_tracking(shipment)})

    try:
        progress = max(0.0, min(1.0, float(body.get('progress', 0.0))))
    except (TypeError, ValueError):
        progress = 0.0

    idx = min(len(coords) - 1, int(round(progress * (len(coords) - 1))))
    lat, lng = coords[idx]
    rem_ratio = max(0.0, 1.0 - progress)
    rem_km = q2(Decimal(str(float(shipment.distance_km) * rem_ratio)))
    rem_eta = max(0, int(round(shipment.estimated_duration_min * rem_ratio)))

    with transaction.atomic():
        from logistics.models import User, Vehicle
        dest_warehouse = (
            User.objects.filter(
                tenant=shipment.tenant, branch=shipment.destination_branch, role='warehouse', is_active=True
            ).order_by('id').first()
            if shipment.destination_branch_id else None
        )
        dest_dispatcher = (
            User.objects.filter(
                tenant=shipment.tenant, branch=shipment.destination_branch, role='dispatcher', is_active=True
            ).order_by('id').first()
            if shipment.destination_branch_id else None
        )

        prev_status = shipment.status
        event_actor = shipment.assigned_driver
        relay_ctx = None

        if relay_points:
            rp = relay_points[0]
            relay_warehouse = User.objects.filter(
                tenant=shipment.tenant, branch_id=rp['id'], role='warehouse', is_active=True
            ).order_by('id').first()
            relay_dispatcher = User.objects.filter(
                tenant=shipment.tenant, branch_id=rp['id'], role='dispatcher', is_active=True
            ).order_by('id').first()
            relay_driver = User.objects.filter(
                tenant=shipment.tenant, branch_id=rp['id'], role='driver', is_active=True
            ).order_by('id').first()
            relay_vehicle = (
                Vehicle.all_objects.filter(
                    tenant=shipment.tenant, home_branch_id=rp['id'], active=True
                ).order_by('id').first()
                or shipment.assigned_vehicle
            )
            relay_ctx = {
                'rp': rp,
                'warehouse': relay_warehouse or relay_dispatcher or shipment.assigned_driver,
                'driver': relay_driver or shipment.assigned_driver,
                'vehicle': relay_vehicle,
                'location': Point(float(rp['lng']), float(rp['lat']), srid=4326),
                'location_label': f"{rp['name']} — {rp['address']}" if rp.get('address') else rp['name'],
            }

        if progress >= 0.99:
            new_status = 'delivered'
            rem_km = Decimal('0.00')
            rem_eta = 0
            shipment.delivered_at = timezone.now()
            shipment.received_by_name = shipment.received_by_name or shipment.recipient_name
            event_actor = (
                dest_dispatcher or dest_warehouse
                if shipment.delivery_modality == 'pickup_office'
                else (shipment.assigned_driver or dest_dispatcher)
            )
            shipment.delivered_by = event_actor
            if shipment.destination_branch_id:
                shipment.current_branch = shipment.destination_branch
        elif progress >= 0.75:
            if shipment.delivery_modality == 'pickup_office':
                new_status = 'at_destination_branch'
                event_actor = dest_warehouse or dest_dispatcher
                if shipment.destination_branch_id:
                    shipment.current_branch = shipment.destination_branch
                if not shipment.recipient_notified_at:
                    shipment.recipient_notified_at = timezone.now()
                    shipment.recipient_notified_by = event_actor
                    shipment.recipient_notification_note = (
                        f"Notificación enviada a {shipment.recipient_name} — "
                        f"Disponible para retiro presentando C.I. y guía {shipment.tracking_code}."
                    )[:255]
            else:
                new_status = 'out_for_delivery'
                event_actor = (relay_ctx['driver'] if relay_ctx else None) or shipment.assigned_driver
        elif relay_ctx and 0.38 <= progress < 0.55:
            new_status = 'at_relay_branch'
            shipment.current_branch_id = relay_ctx['rp']['id']
            event_actor = relay_ctx['warehouse']
        elif relay_ctx and progress >= 0.55:
            new_status = 'in_transit'
            event_actor = relay_ctx['driver']
            if relay_ctx['driver'] and shipment.assigned_driver_id != relay_ctx['driver'].id:
                shipment.assigned_driver = relay_ctx['driver']
            if relay_ctx['vehicle'] and shipment.assigned_vehicle_id != relay_ctx['vehicle'].id:
                shipment.assigned_vehicle = relay_ctx['vehicle']
        else:
            new_status = 'in_transit'
            event_actor = shipment.assigned_driver

        shipment.status = new_status
        shipment.current_location = Point(float(lng), float(lat), srid=4326)
        shipment.remaining_distance_km = rem_km
        shipment.remaining_eta_min = rem_eta
        shipment.save()

        if shipment.assigned_vehicle:
            shipment.assigned_vehicle.update_location(lat, lng)

        if new_status != prev_status:
            if new_status == 'at_relay_branch' and relay_ctx:
                rp = relay_ctx['rp']
                dest_lbl = shipment.destination_branch.name if shipment.destination_branch_id else shipment.destination_address
                # 1. Reception at relay warehouse
                ShipmentEvent.all_objects.create(
                    tenant=shipment.tenant,
                    shipment=shipment,
                    status='at_relay_branch',
                    title=f"Recibido en centro de relevo — {rp['name']}",
                    description=f"Descarga y verificación de piezas en depósito de relevo • Distancia restante: {rem_km} km.",
                    location=relay_ctx['location'],
                    location_label=relay_ctx['location_label'],
                    create_by=relay_ctx['warehouse'],
                )
                # 2. Relay dispatch / route organization at relay warehouse
                relay_drv_name = relay_ctx['driver'].display_name if relay_ctx['driver'] else 'Unidad de relevo'
                ShipmentEvent.all_objects.create(
                    tenant=shipment.tenant,
                    shipment=shipment,
                    status='at_relay_branch',
                    title=f"Relevo organizado y despachado desde {rp['name']}",
                    description=f"Cambio de unidad asignado a {relay_drv_name} hacia {dest_lbl}.",
                    location=relay_ctx['location'],
                    location_label=relay_ctx['location_label'],
                    vehicle=relay_ctx['vehicle'],
                    create_by=relay_ctx['warehouse'],
                )
            elif new_status == 'in_transit' and prev_status == 'at_relay_branch' and relay_ctx:
                rp = relay_ctx['rp']
                # 3. Relay driver confirms departure from relay hub
                ShipmentEvent.all_objects.create(
                    tenant=shipment.tenant,
                    shipment=shipment,
                    status='in_transit',
                    title=f"Vehículo de relevo salió desde {rp['name']}",
                    description=f"Inicio de tramo desde relevo • Distancia restante: {rem_km} km • ETA: {rem_eta} min.",
                    location=relay_ctx['location'],
                    location_label=relay_ctx['location_label'],
                    vehicle=relay_ctx['vehicle'],
                    create_by=relay_ctx['driver'],
                )
            elif new_status != 'in_transit':
                titles = {
                    'at_destination_branch': 'Recibido en oficina destino — Disponible para retiro',
                    'out_for_delivery': 'En ruta de entrega Puerta a Puerta',
                    'delivered': 'Paquete entregado exitosamente (Simulación en vivo)',
                }
                ShipmentEvent.all_objects.create(
                    tenant=shipment.tenant,
                    shipment=shipment,
                    status=new_status,
                    title=titles.get(new_status, f"Estado: {shipment.get_status_display()}"),
                    description=f"Distancia restante: {rem_km} km • ETA: {rem_eta} min.",
                    location=shipment.current_location,
                    location_label=shipment.destination_address if new_status in ('delivered', 'at_destination_branch') else 'En recorrido GPS',
                    vehicle=shipment.assigned_vehicle if new_status == 'out_for_delivery' else None,
                    create_by=event_actor,
                )

    return JsonResponse({'success': True, 'data': serialize_shipment_tracking(shipment)})
