import json
from decimal import Decimal
from django.contrib.gis.geos import Point
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from logistics.decorators import ratelimit
from logistics.models import Shipment, ShipmentEvent
from logistics.services.tracking_sse import serialize_shipment_tracking, shipment_sse_stream
from logistics.utils.decimal_utils import q2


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


def api_tracking_snapshot(request, tracking_code):
    shipment = get_object_or_404(
        Shipment.all_objects.select_related('tenant', 'assigned_driver', 'assigned_vehicle', 'destination_branch').prefetch_related('events'),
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
        Shipment.all_objects.select_related('tenant', 'assigned_vehicle', 'destination_branch'),
        tracking_code__iexact=tracking_code.strip(),
    )
    body = json.loads(request.body) if request.body else {}
    action = body.get('action', 'step')

    coords = shipment.get_route_coords_latlng()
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
        prev_status = shipment.status
        if progress >= 0.99:
            new_status = 'delivered'
            rem_km = Decimal('0.00')
            rem_eta = 0
            shipment.delivered_at = timezone.now()
            shipment.received_by_name = shipment.received_by_name or shipment.recipient_name
        elif progress >= 0.70:
            new_status = 'at_destination_branch' if shipment.delivery_modality == 'pickup_office' else 'out_for_delivery'
        else:
            new_status = 'in_transit'

        shipment.status = new_status
        shipment.current_location = Point(float(lng), float(lat), srid=4326)
        shipment.remaining_distance_km = rem_km
        shipment.remaining_eta_min = rem_eta
        shipment.save()

        if shipment.assigned_vehicle:
            shipment.assigned_vehicle.update_location(lat, lng)

        if new_status != prev_status:
            titles = {
                'in_transit': 'En tránsito nacional hacia destino',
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
            )

    return JsonResponse({'success': True, 'data': serialize_shipment_tracking(shipment)})
