import json
import time
from django.utils import timezone
from logistics.models import Branch, Shipment


def get_shipment_relay_points(shipment: Shipment, relay_plan=None) -> list:
    """Return ordered list of intermediate relay/hub branches with coordinates for a shipment."""
    if not shipment or not shipment.origin_branch_id or not shipment.destination_branch_id:
        return []
    if shipment.origin_branch_id == shipment.destination_branch_id:
        return []

    if relay_plan is None:
        try:
            from logistics.services.pricing import plan_multi_leg_hub_route
            relay_plan = plan_multi_leg_hub_route(shipment.origin_branch, shipment.destination_branch)
        except Exception:
            relay_plan = None

    ordered_ids = []
    if relay_plan and relay_plan.get('relay_branch_ids'):
        for bid in relay_plan['relay_branch_ids']:
            if bid not in ordered_ids:
                ordered_ids.append(bid)

    # Also include any intermediate branches present in executed custody legs
    excluded = {shipment.origin_branch_id, shipment.destination_branch_id}
    for leg in shipment.legs.all().order_by('leg_number', 'id'):
        for bid in (leg.from_branch_id, leg.to_branch_id):
            if bid and bid not in excluded and bid not in ordered_ids:
                ordered_ids.append(bid)

    if not ordered_ids:
        return []

    branches_by_id = {b.id: b for b in Branch.all_objects.filter(id__in=ordered_ids)}
    relay_points = []
    for idx, bid in enumerate(ordered_ids, start=1):
        b = branches_by_id.get(bid)
        if not b or not b.location:
            continue
        relay_points.append({
            'id': b.id,
            'index': idx,
            'name': b.name,
            'code': b.code,
            'city': b.city,
            'address': b.address,
            'lat': b.latitude,
            'lng': b.longitude,
        })
    return relay_points


def _coords_pass_near_point(coords_latlng, lat, lng, max_km=0.35):
    from logistics.services.routing import haversine_km
    for pt in coords_latlng:
        if haversine_km(float(pt[0]), float(pt[1]), float(lat), float(lng)) <= max_km:
            return True
    return False


def get_shipment_route_coords_through_relays(shipment: Shipment, relay_points=None) -> list:
    """
    Return the shipment's route polyline ensuring it passes strictly THROUGH every relay point.
    If an existing shipment has a legacy direct polyline bypassing a relay hub, recalculate via
    calculate_multi_waypoint_route and persist the updated LineString.
    """
    coords = shipment.get_route_coords_latlng()
    if relay_points is None:
        relay_points = get_shipment_relay_points(shipment)
    if not relay_points:
        return coords

    needs_recalc = len(coords) < 2 or any(
        not _coords_pass_near_point(coords, rp['lat'], rp['lng'])
        for rp in relay_points
        if rp.get('lat') is not None and rp.get('lng') is not None
    )
    if not needs_recalc:
        return coords

    o_lat, o_lng = shipment.origin_lat, shipment.origin_lng
    d_lat, d_lng = shipment.destination_lat, shipment.destination_lng
    if o_lat is None or o_lng is None or d_lat is None or d_lng is None:
        return coords

    waypoints = (
        [[float(o_lat), float(o_lng)]]
        + [[float(rp['lat']), float(rp['lng'])] for rp in relay_points if rp.get('lat') is not None and rp.get('lng') is not None]
        + [[float(d_lat), float(d_lng)]]
    )
    try:
        from logistics.services.routing import calculate_multi_waypoint_route
        route_info = calculate_multi_waypoint_route(waypoints)
        if route_info and route_info.get('coords_latlng'):
            if route_info.get('linestring') and shipment.pk:
                Shipment.all_objects.filter(pk=shipment.pk).update(route_geometry=route_info['linestring'])
                shipment.route_geometry = route_info['linestring']
            return route_info['coords_latlng']
    except Exception:
        pass
    return coords


def serialize_shipment_tracking(shipment: Shipment) -> dict:
    """Serialize full public tracking payload for initial render & live SSE updates."""
    events = list(
        shipment.events.exclude(location_label='En recorrido GPS').order_by('create_date', 'id')[:25]
    )
    relay_points = get_shipment_relay_points(shipment)
    route_coords = get_shipment_route_coords_through_relays(shipment, relay_points=relay_points)

    if shipment.status == 'delivered':
        estimated_days_label = 'Entregado'
    elif shipment.status == 'at_destination_branch':
        estimated_days_label = 'Disponible para retiro'
    else:
        estimated_days_label = ''
        if shipment.origin_branch and shipment.destination_branch:
            try:
                from logistics.services.pricing import plan_multi_leg_hub_route
                plan = plan_multi_leg_hub_route(shipment.origin_branch, shipment.destination_branch)
                estimated_days_label = plan.get('estimated_days_label') or ''
            except Exception:
                estimated_days_label = ''
        if not estimated_days_label:
            dist = float(shipment.distance_km or 0)
            if shipment.service_level == 'express' or dist <= 80:
                estimated_days_label = '1 día hábil'
            elif dist <= 350:
                estimated_days_label = '1 a 2 días hábiles'
            else:
                estimated_days_label = '2 a 4 días hábiles'

    public_titles = {
        'created': 'Paquete recibido en oficina de origen',
        'in_transit': 'En tránsito',
        'out_for_delivery': 'En tránsito',
        'at_relay_branch': 'En centro de distribución',
        'at_destination_branch': 'Disponible para retiro en oficina destino',
        'delivered': 'Paquete entregado',
        'failed': 'Entrega pendiente de reprogramación',
        'cancelled': 'Envío cancelado',
    }
    public_events = []
    last_key = None
    for ev in events:
        if ev.status == 'assigned':
            continue
        p_title = public_titles.get(ev.status)
        if not p_title:
            continue
        if ev.status == 'created' and shipment.origin_branch:
            p_loc = shipment.origin_branch.city
        elif ev.status in ('at_destination_branch', 'delivered') and shipment.destination_branch:
            p_loc = shipment.destination_branch.city
        elif ev.status in ('in_transit', 'out_for_delivery'):
            p_loc = ''
        else:
            p_loc = ''
        key = (p_title, p_loc)
        if key == last_key:
            continue
        last_key = key
        public_events.append({
            'id': ev.id,
            'status': ev.status,
            'title': p_title,
            'location_label': p_loc,
            'timestamp': timezone.localtime(ev.create_date).strftime('%d/%m/%Y %H:%M'),
        })

    return {
        'tracking_code': shipment.tracking_code,
        'recipient_name': shipment.recipient_name,
        'weight_kg': f"{shipment.weight_kg} kg",
        'origin_label': f"{shipment.origin_branch.code} — {shipment.origin_branch.name}" if shipment.origin_branch else shipment.origin_address,
        'destination_label': f"{shipment.destination_branch.code} — {shipment.destination_branch.name}" if shipment.destination_branch else shipment.destination_address,
        'estimated_days_label': estimated_days_label,
        'tenant': {
            'name': shipment.tenant.name,
            'code_prefix': shipment.tenant.code_prefix,
            'primary_color': shipment.tenant.primary_color,
            'secondary_color': shipment.tenant.secondary_color,
            'currency_symbol': shipment.tenant.currency_symbol,
            'phone': shipment.tenant.phone,
        },
        'status': shipment.status,
        'status_display': shipment.get_status_display(),
        'shipping_scope': shipment.shipping_scope,
        'shipping_scope_display': shipment.get_shipping_scope_display(),
        'payment_modality': shipment.payment_modality,
        'payment_modality_display': shipment.get_payment_modality_display(),
        'delivery_modality': shipment.delivery_modality,
        'delivery_modality_display': shipment.get_delivery_modality_display(),
        'package_type_display': shipment.get_package_type_display(),
        'service_level': shipment.service_level,
        'service_level_display': shipment.get_service_level_display(),
        'progress': shipment.progress_percentage,
        'destination_branch_name': shipment.destination_branch.name if shipment.destination_branch else '',
        'origin': {
            'address': shipment.origin_address,
            'lat': shipment.origin_lat,
            'lng': shipment.origin_lng,
        },
        'destination': {
            'address': shipment.destination_address,
            'lat': shipment.destination_lat,
            'lng': shipment.destination_lng,
        },
        'current': {
            'lat': shipment.current_lat,
            'lng': shipment.current_lng,
        },
        'distance_km': float(shipment.distance_km),
        'estimated_duration_min': shipment.estimated_duration_min,
        'remaining_distance_km': float(shipment.remaining_distance_km),
        'remaining_eta_min': shipment.remaining_eta_min,
        'route_coords': route_coords,
        'relay_points': relay_points,
        'delivered_at': timezone.localtime(shipment.delivered_at).strftime('%d/%m/%Y %H:%M') if shipment.delivered_at else None,
        'updated_at': shipment.write_date.isoformat() if shipment.write_date else '',
        'events': public_events,
    }


def shipment_sse_stream(tracking_code: str, max_seconds: int = 55, poll_interval: float = 1.0):
    """
    Native Django Server-Sent Events (SSE) generator.
    Streams JSON tracking snapshots immediately on connect and whenever shipment state/coords change.
    """
    start_time = time.monotonic()
    last_signature = None

    while (time.monotonic() - start_time) < max_seconds:
        shipment = (
            Shipment.all_objects.select_related('tenant', 'assigned_driver', 'assigned_vehicle', 'origin_branch', 'destination_branch')
            .prefetch_related('events', 'legs')
            .filter(tracking_code__iexact=tracking_code)
            .first()
        )
        if not shipment:
            yield f"event: not_found\ndata: {json.dumps({'error': 'Guía no encontrada'})}\n\n"
            return

        latest_event = shipment.events.order_by('-id').first()
        sig = (
            shipment.status,
            round(shipment.current_lat or 0, 5),
            round(shipment.current_lng or 0, 5),
            float(shipment.remaining_distance_km),
            shipment.remaining_eta_min,
            latest_event.id if latest_event else 0,
        )

        if sig != last_signature:
            payload = serialize_shipment_tracking(shipment)
            yield f"event: shipment_update\ndata: {json.dumps(payload)}\n\n"
            last_signature = sig
            if shipment.status == 'delivered' and (time.monotonic() - start_time) > 2:
                return
        else:
            yield ": heartbeat\n\n"

        time.sleep(poll_interval)
