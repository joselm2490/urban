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
from .common import _run_tsp_for_route, _route_allowed_for_user, _serialize_route_stops, _collect_route_relay_points
@login_required
@tenant_required
@requires_functionality('optimize_routes')
def api_optimize_route_tsp(request, pk):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    route = get_object_or_404(DeliveryRoute, pk=pk)
    if not _route_allowed_for_user(request.user, route):
        return JsonResponse({'success': False, 'error': 'Solo puedes optimizar rutas de tu propia sucursal.'}, status=403)
    result = _run_tsp_for_route(route)
    if not result:
        return JsonResponse({'success': False, 'error': 'La ruta no tiene paradas para optimizar.'}, status=400)

    stops = list(
        route.stops.select_related(
            'shipment',
            'shipment__origin_branch',
            'shipment__destination_branch',
            'target_branch',
        ).order_by('sequence_order', 'id')
    )
    return JsonResponse({
        'success': True,
        'provider': result['provider'],
        'total_distance_km': float(route.total_distance_km),
        'estimated_duration_min': route.estimated_duration_min,
        'distance_saved_km': float(route.distance_saved_km),
        'route_coords': route.get_route_coords_latlng(),
        'stops': _serialize_route_stops(stops),
        'relay_points': _collect_route_relay_points(route, stops),
    })
@login_required
@tenant_required
@requires_functionality(('optimize_routes', 'access_driver_app'))
def api_start_route(request, pk):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    route = get_object_or_404(DeliveryRoute, pk=pk)
    if not _route_allowed_for_user(request.user, route):
        return JsonResponse({'success': False, 'error': 'Solo puedes iniciar rutas de tu propia sucursal.'}, status=403)
    if not route.driver_id:
        return JsonResponse({'success': False, 'error': 'No se puede iniciar una ruta sin un Conductor asignado.'}, status=400)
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
                    vehicle=route.vehicle,
                    create_by=route.driver or request.user,
                )

    return JsonResponse({'success': True, 'message': f"Ruta {route.code} iniciada. Los clientes ahora ven el envío en reparto."})
@login_required
@tenant_required
@requires_functionality('optimize_routes')
def api_cancel_route(request, pk):
    is_ajax = (
        request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        or 'application/json' in (request.headers.get('Accept') or '')
    )
    if request.method != 'POST':
        if is_ajax:
            return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)
        return redirect('logistics:route_detail', pk=pk)

    route = get_object_or_404(DeliveryRoute, pk=pk)
    if not _route_allowed_for_user(request.user, route):
        msg = 'Solo puedes cancelar rutas de tu propia sucursal.'
        if is_ajax:
            return JsonResponse({'success': False, 'error': msg}, status=403)
        messages.error(request, msg)
        return redirect('logistics:route_list')

    if route.status not in ('planned', 'optimized'):
        msg = 'Solo se pueden cancelar rutas en estado Planificada u Optimizada (antes de despachar).'
        if is_ajax:
            return JsonResponse({'success': False, 'error': msg}, status=400)
        messages.error(request, msg)
        return redirect('logistics:route_detail', pk=route.pk)

    from logistics.models import ShipmentPiece

    with transaction.atomic():
        route.status = 'cancelled'
        route.save(update_fields=['status', 'write_date'])
        if route.vehicle and route.vehicle.status == 'on_route':
            route.vehicle.status = 'available'
            route.vehicle.save(update_fields=['status', 'write_date'])

        for st in route.stops.select_related('shipment').all():
            ship = st.shipment
            if not ship or ship.status in ('delivered', 'cancelled'):
                continue
            ShipmentLeg.objects.filter(
                shipment=ship,
                driver_id=route.driver_id,
                status='pending_driver_check',
            ).delete()
            reverted_piece_status = (
                'at_relay'
                if (ship.current_branch_id and ship.origin_branch_id and ship.current_branch_id != ship.origin_branch_id)
                else 'registered'
            )
            ShipmentPiece.all_objects.filter(shipment=ship, status='loaded').update(status=reverted_piece_status)

            if ship.status == 'assigned':
                ship.status = (
                    'at_relay_branch'
                    if (ship.current_branch_id and ship.origin_branch_id and ship.current_branch_id != ship.origin_branch_id)
                    else 'created'
                )
            if ship.assigned_driver_id == route.driver_id:
                ship.assigned_driver = None
            if ship.assigned_vehicle_id == route.vehicle_id:
                ship.assigned_vehicle = None
            ship.save()

            ShipmentEvent.objects.create(
                tenant=request.tenant,
                shipment=ship,
                status=ship.status,
                title=f"Ruta {route.code} cancelada antes de despacho",
                description="El envío vuelve a quedar disponible en sucursal para reasignación.",
                location=route.origin_branch.location if route.origin_branch else ship.origin_location,
                location_label=route.origin_branch.name if route.origin_branch else ship.origin_address,
                create_by=request.user,
            )

    msg = f"Ruta {route.code} cancelada. Los paquetes quedaron disponibles en sucursal."
    if is_ajax:
        return JsonResponse({'success': True, 'message': msg})
    messages.success(request, msg)
    next_url = request.POST.get('next')
    if next_url and next_url.startswith('/'):
        return redirect(next_url)
    return redirect('logistics:route_list')
