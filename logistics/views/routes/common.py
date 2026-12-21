from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from logistics.decorators import requires_functionality, tenant_required
from logistics.models import Branch, DeliveryRoute, RouteStop, Shipment, ShipmentEvent, ShipmentLeg, User, Vehicle
from logistics.services.routing import optimize_multi_stop_route
def _run_tsp_for_route(route: DeliveryRoute):
    """Run OSRM Trip (TSP) optimization on a DeliveryRoute and persist ordered stops & geometry."""
    stops_qs = list(route.stops.select_related('shipment', 'shipment__destination_branch', 'target_branch').order_by('sequence_order', 'id'))
    if not stops_qs:
        return None

    if route.origin_branch and route.origin_branch.location:
        o_lat, o_lng = route.origin_branch.latitude, route.origin_branch.longitude
    else:
        o_lat, o_lng = stops_qs[0].shipment.origin_lat, stops_qs[0].shipment.origin_lng

    stops_payload = [
        {'id': st.id, 'lat': st.stop_lat, 'lng': st.stop_lng}
        for st in stops_qs
        if st.stop_lat is not None and st.stop_lng is not None
    ]

    result = optimize_multi_stop_route(o_lat, o_lng, stops_payload)
    stop_map = {st.id: st for st in stops_qs}
    leg_map = {leg['stop_id']: leg for leg in result['legs']}

    with transaction.atomic():
        for new_seq, stop_id in enumerate(result['ordered_stop_ids'], start=1):
            st = stop_map[stop_id]
            leg = leg_map.get(stop_id, {})
            st.sequence_order = new_seq
            st.leg_distance_km = leg.get('distance_km', 0)
            st.leg_duration_min = leg.get('duration_min', 0)
            st.save(update_fields=['sequence_order', 'leg_distance_km', 'leg_duration_min', 'write_date'])

        route.is_optimized = True
        if route.status == 'planned':
            route.status = 'optimized'
        route.total_distance_km = result['total_distance_km']
        route.estimated_duration_min = result['estimated_duration_min']
        route.distance_saved_km = result['distance_saved_km']
        route.route_geometry = result['linestring']
        route.save()

    return result
def _route_allowed_for_user(user, route) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_super_admin or not user.branch_id:
        return True
    if user.role == 'driver' and route.driver_id == user.id:
        return True
    return route.origin_branch_id == user.branch_id
def _serialize_route_stops(stops):
    serialized = []
    for st in stops:
        is_relay = st.is_relay_stop
        dest_branch = st.shipment.destination_branch
        serialized.append({
            'id': st.id,
            'order': st.sequence_order,
            'tracking_code': st.shipment.tracking_code,
            'recipient': st.shipment.recipient_name,
            'address': st.stop_label,
            'lat': st.stop_lat,
            'lng': st.stop_lng,
            'leg_km': float(st.leg_distance_km),
            'leg_min': st.leg_duration_min,
            'completed': st.completed,
            'status': st.shipment.get_status_display(),
            'is_relay': is_relay,
            'relay_branch_name': st.target_branch.name if st.target_branch_id else '',
            'relay_branch_code': st.target_branch.code if st.target_branch_id else '',
            'final_destination': dest_branch.name if dest_branch else st.shipment.destination_address,
        })
    return serialized
def _collect_route_relay_points(route, stops):
    """Collect all relay/hub points across the shipments in this route so the map always marks them."""
    from logistics.services.pricing import plan_multi_leg_hub_route

    relay_by_branch_id = {}
    stop_branch_ids = {st.target_branch_id for st in stops if st.is_relay_stop and st.target_branch_id}

    def _register_branch(branch, tracking_code, is_current_stop=False):
        if not branch or not branch.location:
            return
        entry = relay_by_branch_id.get(branch.id)
        if not entry:
            relay_by_branch_id[branch.id] = {
                'id': branch.id,
                'name': branch.name,
                'code': branch.code,
                'city': branch.city,
                'address': branch.address,
                'lat': branch.latitude,
                'lng': branch.longitude,
                'is_current_stop': is_current_stop,
                'tracking_codes': [tracking_code],
            }
        else:
            if is_current_stop:
                entry['is_current_stop'] = True
            if tracking_code not in entry['tracking_codes']:
                entry['tracking_codes'].append(tracking_code)

    planned_ids_to_fetch = {}
    for st in stops:
        ship = st.shipment
        if st.is_relay_stop and st.target_branch:
            _register_branch(st.target_branch, ship.tracking_code, is_current_stop=True)
        origin_b = route.origin_branch or ship.origin_branch
        dest_b = ship.destination_branch
        if origin_b and dest_b and origin_b.id != dest_b.id:
            try:
                plan = plan_multi_leg_hub_route(origin_b, dest_b)
                for bid in plan.get('relay_branch_ids') or []:
                    planned_ids_to_fetch.setdefault(bid, []).append(ship.tracking_code)
            except Exception:
                pass

    missing_ids = [bid for bid in planned_ids_to_fetch if bid not in relay_by_branch_id]
    if missing_ids:
        for b in Branch.all_objects.filter(id__in=missing_ids):
            for tc in planned_ids_to_fetch.get(b.id, []):
                _register_branch(b, tc, is_current_stop=(b.id in stop_branch_ids))

    result = []
    for idx, item in enumerate(relay_by_branch_id.values(), start=1):
        item['relay_index'] = idx
        result.append(item)
    return result
