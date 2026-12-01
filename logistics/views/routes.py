from datetime import timedelta
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from logistics.decorators import requires_role, tenant_required
from logistics.models import Branch, DeliveryRoute, RouteStop, Shipment, ShipmentEvent, User, Vehicle
from logistics.services.routing import optimize_multi_stop_route


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def route_list_view(request):
    routes = DeliveryRoute.objects.select_related('origin_branch', 'driver', 'vehicle').prefetch_related('stops')
    return render(request, 'routes/route_list.html', {'routes': routes})


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def route_create_view(request):
    branches = Branch.objects.filter(active=True)
    drivers = User.objects.filter(tenant=request.tenant, role='driver', is_active=True)
    vehicles = Vehicle.objects.filter(active=True)
    pending_shipments = Shipment.objects.filter(status__in=['created', 'assigned', 'in_transit']).order_by('-create_date')

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip() or f"Ruta Urbana {timezone.localdate().strftime('%d/%m/%Y')}"
        route_date = request.POST.get('route_date') or timezone.localdate().isoformat()
        branch = Branch.objects.filter(pk=request.POST.get('origin_branch')).first() or branches.first()
        driver = User.objects.filter(pk=request.POST.get('driver'), tenant=request.tenant, role='driver').first()
        vehicle = Vehicle.objects.filter(pk=request.POST.get('vehicle')).first()
        shipment_ids = request.POST.getlist('shipment_ids')

        if not shipment_ids:
            messages.error(request, 'Debes seleccionar al menos un envío para crear la ruta.')
            return redirect('logistics:route_create')

        selected_shipments = list(Shipment.objects.filter(pk__in=shipment_ids))
        with transaction.atomic():
            route = DeliveryRoute.objects.create(
                tenant=request.tenant,
                name=name,
                route_date=route_date,
                origin_branch=branch,
                driver=driver,
                vehicle=vehicle,
                status='planned',
            )
            for idx, ship in enumerate(selected_shipments, start=1):
                RouteStop.objects.create(
                    tenant=request.tenant,
                    route=route,
                    shipment=ship,
                    sequence_order=idx,
                )
                ship.assigned_driver = driver or ship.assigned_driver
                ship.assigned_vehicle = vehicle or ship.assigned_vehicle
                if ship.status == 'created':
                    ship.status = 'assigned'
                ship.save()
                ShipmentEvent.objects.create(
                    tenant=request.tenant,
                    shipment=ship,
                    status=ship.status,
                    title=f"Incluido en ruta {route.code}",
                    description=f"Parada #{idx} asignada a {driver.display_name if driver else 'repartidor'}.",
                    location=ship.current_location or ship.origin_location,
                    location_label=branch.name if branch else ship.origin_address,
                )

        if request.POST.get('auto_optimize') == '1':
            _run_tsp_for_route(route)
            messages.success(request, f"Ruta {route.code} creada y optimizada automáticamente con TSP.")
        else:
            messages.success(request, f"Ruta {route.code} creada con {len(selected_shipments)} parada(s).")
        return redirect('logistics:route_detail', pk=route.pk)

    return render(request, 'routes/route_create.html', {
        'branches': branches,
        'drivers': drivers,
        'vehicles': vehicles,
        'pending_shipments': pending_shipments,
        'today': timezone.localdate().isoformat(),
    })


def _run_tsp_for_route(route: DeliveryRoute):
    """Run OSRM Trip (TSP) optimization on a DeliveryRoute and persist ordered stops & geometry."""
    stops_qs = list(route.stops.select_related('shipment').order_by('sequence_order', 'id'))
    if not stops_qs:
        return None

    if route.origin_branch and route.origin_branch.location:
        o_lat, o_lng = route.origin_branch.latitude, route.origin_branch.longitude
    else:
        o_lat, o_lng = stops_qs[0].shipment.origin_lat, stops_qs[0].shipment.origin_lng

    stops_payload = [
        {'id': st.id, 'lat': st.shipment.destination_lat, 'lng': st.shipment.destination_lng}
        for st in stops_qs
        if st.shipment.destination_lat is not None and st.shipment.destination_lng is not None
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


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher', 'driver')
def route_detail_view(request, pk):
    route = get_object_or_404(
        DeliveryRoute.objects.select_related('origin_branch', 'driver', 'vehicle'),
        pk=pk,
    )
    stops = list(route.stops.select_related('shipment').order_by('sequence_order', 'id'))
    stops_json = [
        {
            'id': st.id,
            'order': st.sequence_order,
            'tracking_code': st.shipment.tracking_code,
            'recipient': st.shipment.recipient_name,
            'address': st.shipment.destination_address,
            'lat': st.shipment.destination_lat,
            'lng': st.shipment.destination_lng,
            'leg_km': float(st.leg_distance_km),
            'leg_min': st.leg_duration_min,
            'completed': st.completed,
            'status': st.shipment.get_status_display(),
        }
        for st in stops
    ]
    depot = None
    if route.origin_branch and route.origin_branch.location:
        depot = {
            'name': route.origin_branch.name,
            'lat': route.origin_branch.latitude,
            'lng': route.origin_branch.longitude,
        }

    return render(request, 'routes/route_detail.html', {
        'route': route,
        'stops': stops,
        'stops_json': stops_json,
        'depot_json': depot,
        'route_coords': route.get_route_coords_latlng(),
    })


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def api_optimize_route_tsp(request, pk):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    route = get_object_or_404(DeliveryRoute, pk=pk)
    result = _run_tsp_for_route(route)
    if not result:
        return JsonResponse({'success': False, 'error': 'La ruta no tiene paradas para optimizar.'}, status=400)

    stops = list(route.stops.select_related('shipment').order_by('sequence_order', 'id'))
    return JsonResponse({
        'success': True,
        'provider': result['provider'],
        'total_distance_km': float(route.total_distance_km),
        'estimated_duration_min': route.estimated_duration_min,
        'distance_saved_km': float(route.distance_saved_km),
        'route_coords': route.get_route_coords_latlng(),
        'stops': [
            {
                'id': st.id,
                'order': st.sequence_order,
                'tracking_code': st.shipment.tracking_code,
                'recipient': st.shipment.recipient_name,
                'address': st.shipment.destination_address,
                'lat': st.shipment.destination_lat,
                'lng': st.shipment.destination_lng,
                'leg_km': float(st.leg_distance_km),
                'leg_min': st.leg_duration_min,
                'completed': st.completed,
                'status': st.shipment.get_status_display(),
            }
            for st in stops
        ],
    })


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher', 'driver')
def api_start_route(request, pk):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    route = get_object_or_404(DeliveryRoute, pk=pk)
    with transaction.atomic():
        route.status = 'in_progress'
        route.save(update_fields=['status', 'write_date'])
        if route.vehicle:
            route.vehicle.status = 'on_route'
            route.vehicle.save(update_fields=['status', 'write_date'])

        cumulative_min = 0
        for st in route.stops.select_related('shipment').order_by('sequence_order'):
            ship = st.shipment
            if ship.status not in ('delivered', 'cancelled'):
                cumulative_min += max(5, st.leg_duration_min or ship.estimated_duration_min or 15)
                ship.status = 'out_for_delivery'
                ship.remaining_eta_min = cumulative_min
                ship.eta_timestamp = timezone.now() + timedelta(minutes=cumulative_min)
                ship.save()
                ShipmentEvent.objects.create(
                    tenant=request.tenant,
                    shipment=ship,
                    status='out_for_delivery',
                    title=f"Vehículo salió a reparto (Ruta {route.code})",
                    description=f"Parada #{st.sequence_order} • ETA aprox. {cumulative_min} min.",
                    location=route.origin_branch.location if route.origin_branch else ship.origin_location,
                    location_label=route.origin_branch.name if route.origin_branch else ship.origin_address,
                )

    return JsonResponse({'success': True, 'message': f"Ruta {route.code} iniciada. Los clientes ahora ven el envío en reparto."})
