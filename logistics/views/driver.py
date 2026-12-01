import json
from decimal import Decimal
from django.contrib.auth.decorators import login_required
from django.contrib.gis.geos import Point
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from logistics.decorators import requires_role, tenant_required
from logistics.models import DeliveryRoute, RouteStop, Shipment, ShipmentEvent
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2


@login_required
@tenant_required
@requires_role('driver', 'company_admin', 'dispatcher')
def driver_dashboard_view(request):
    """Simplified mobile-first delivery dashboard for drivers."""
    user = request.user
    routes_qs = DeliveryRoute.objects.select_related('origin_branch', 'vehicle', 'driver').prefetch_related(
        'stops__shipment'
    ).filter(status__in=['planned', 'optimized', 'in_progress'])

    if user.role == 'driver':
        routes_qs = routes_qs.filter(driver=user)

    active_route = routes_qs.order_by('-route_date', '-id').first()
    stops = list(active_route.stops.select_related('shipment').order_by('sequence_order')) if active_route else []

    # Also include direct shipments assigned to this driver outside a route
    route_shipment_ids = {s.shipment_id for s in stops}
    direct_shipments_qs = Shipment.objects.filter(
        status__in=['assigned', 'in_transit', 'out_for_delivery']
    ).exclude(id__in=route_shipment_ids)
    if user.role == 'driver':
        direct_shipments_qs = direct_shipments_qs.filter(assigned_driver=user)
    direct_shipments = list(direct_shipments_qs[:20])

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
            'recipient': st.shipment.recipient_name,
            'phone': st.shipment.recipient_phone,
            'address': st.shipment.destination_address,
            'lat': st.shipment.destination_lat,
            'lng': st.shipment.destination_lng,
            'completed': st.completed or st.shipment.status == 'delivered',
        }
        for st in stops
    ]

    return render(request, 'driver/driver_dashboard.html', {
        'active_route': active_route,
        'stops': stops,
        'stops_json': stops_json,
        'route_coords': active_route.get_route_coords_latlng() if active_route else [],
        'direct_shipments': direct_shipments,
        'delivered_today_count': delivered_today.count(),
        'pending_stops_count': sum(1 for st in stops if not st.completed and st.shipment.status != 'delivered'),
    })


@login_required
@tenant_required
@requires_role('driver', 'company_admin', 'dispatcher')
def api_driver_confirm_delivery(request, pk):
    """Confirm delivery with digital signature (Base64 PNG) and/or proof photo."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    shipment = get_object_or_404(Shipment, pk=pk)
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
            f"Entrega confirmada por repartidor. Recibido por: {received_by}",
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

        # Mark corresponding RouteStop(s) completed and close route if all done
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
                    route.vehicle.save(update_fields=['status', 'write_date'])

    return JsonResponse({
        'success': True,
        'tracking_code': shipment.tracking_code,
        'message': f"Entrega de {shipment.tracking_code} confirmada exitosamente.",
    })


@login_required
@tenant_required
@requires_role('driver', 'company_admin', 'dispatcher')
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
