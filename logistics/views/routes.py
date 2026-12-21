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


@login_required
@tenant_required
@requires_functionality(('view_routes', 'optimize_routes'))
def route_list_view(request):
    q = (request.GET.get('q') or '').strip()
    date_from = (request.GET.get('date_from') or '').strip()
    date_to = (request.GET.get('date_to') or '').strip()
    origin_branch_filter = (request.GET.get('origin_branch_id') or '').strip()
    driver_filter = (request.GET.get('driver_id') or '').strip()
    tsp_filter = (request.GET.get('tsp') or '').strip()
    status_filter = (request.GET.get('status') or '').strip()

    routes = (
        DeliveryRoute.objects
        .select_related('origin_branch', 'driver', 'vehicle')
        .prefetch_related('stops')
        .order_by('-route_date', '-id')
    )
    if not request.user.is_super_admin and request.user.branch_id:
        routes = routes.filter(origin_branch_id=request.user.branch_id)

    branch_choices = Branch.objects.filter(active=True).order_by('city', 'name')
    if not request.user.is_super_admin and request.user.branch_id:
        branch_choices = branch_choices.filter(id=request.user.branch_id)

    driver_ids = routes.exclude(driver_id__isnull=True).values_list('driver_id', flat=True).distinct()
    driver_choices = User.objects.filter(id__in=driver_ids).order_by('first_name', 'last_name', 'username')

    if date_from:
        routes = routes.filter(route_date__gte=date_from)
    if date_to:
        routes = routes.filter(route_date__lte=date_to)
    if origin_branch_filter.isdigit():
        routes = routes.filter(origin_branch_id=int(origin_branch_filter))
    if driver_filter.isdigit():
        routes = routes.filter(driver_id=int(driver_filter))
    if tsp_filter == '1':
        routes = routes.filter(is_optimized=True)
    elif tsp_filter == '0':
        routes = routes.filter(is_optimized=False)

    kpi_base = routes
    total_count = kpi_base.count()
    counts_by_status = {
        row['status']: row['c']
        for row in kpi_base.values('status').annotate(c=Count('id'))
    }
    status_meta = [
        ('planned', 'Planificadas', 'Planificada', 'event_note', 'var(--color-secondary)'),
        ('optimized', 'Optimizadas', 'Optimizada (TSP)', 'route', 'var(--color-primary)'),
        ('in_progress', 'En Recorrido', 'En Recorrido', 'local_shipping', 'var(--color-primary)'),
        ('completed', 'Completadas', 'Completada', 'check_circle', 'var(--color-success)'),
        ('cancelled', 'Canceladas', 'Cancelada', 'cancel', 'var(--color-secondary)'),
    ]
    status_cards = [{
        'code': '',
        'label': 'Total Rutas',
        'full_label': 'Todas las rutas',
        'icon': 'alt_route',
        'color': 'var(--color-primary)',
        'count': total_count,
    }]
    for code, short_label, full_label, icon, color in status_meta:
        status_cards.append({
            'code': code,
            'label': short_label,
            'full_label': full_label,
            'icon': icon,
            'color': color,
            'count': counts_by_status.get(code, 0),
        })

    if status_filter:
        routes = routes.filter(status=status_filter)
    if q:
        routes = routes.filter(
            Q(code__icontains=q)
            | Q(name__icontains=q)
            | Q(driver__first_name__icontains=q)
            | Q(driver__last_name__icontains=q)
            | Q(driver__username__icontains=q)
            | Q(driver__worker_code__icontains=q)
            | Q(vehicle__plate__icontains=q)
            | Q(vehicle__vehicle_code__icontains=q)
            | Q(origin_branch__name__icontains=q)
        )

    routes_list = list(routes)
    from .pagination import paginate_queryset
    page_obj, per_page = paginate_queryset(request, routes_list)

    return render(request, 'routes/route_list.html', {
        'routes': page_obj.object_list,
        'page_obj': page_obj,
        'per_page': per_page,
        'filtered_count': len(routes_list),
        'q': q,
        'date_from': date_from,
        'date_to': date_to,
        'origin_branch_filter': origin_branch_filter,
        'driver_filter': driver_filter,
        'tsp_filter': tsp_filter,
        'status_filter': status_filter,
        'status_choices': DeliveryRoute.STATUS_CHOICES,
        'branch_choices': branch_choices,
        'driver_choices': driver_choices,
        'status_cards': status_cards,
    })


@login_required
@tenant_required
@requires_functionality('optimize_routes')
def route_create_view(request):
    user_branch_id = (
        request.user.branch_id
        if (not request.user.is_super_admin and request.user.branch_id)
        else None
    )
    branches = Branch.objects.filter(active=True)
    if user_branch_id:
        branches = branches.filter(pk=user_branch_id)
    target_branches = Branch.objects.filter(active=True).order_by('-is_hub', 'branch_level', 'city', 'name')
    if user_branch_id:
        target_branches = target_branches.exclude(pk=user_branch_id)

    drivers = User.objects.filter(tenant=request.tenant, role='driver', is_active=True)
    vehicles = Vehicle.objects.filter(active=True)
    open_leg_ship_ids = ShipmentLeg.objects.filter(
        status__in=['pending_driver_check', 'in_transit', 'driver_arrived']
    ).values_list('shipment_id', flat=True)
    pending_shipments_qs = (
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'current_branch')
        .prefetch_related('pieces')
        .filter(status__in=['created', 'assigned', 'at_relay_branch'])
        .exclude(pk__in=open_leg_ship_ids)
        .order_by('-create_date')
    )
    if user_branch_id:
        drivers = drivers.filter(branch_id=user_branch_id)
        vehicles = vehicles.filter(home_branch_id=user_branch_id)
        pending_shipments_qs = pending_shipments_qs.filter(
            Q(current_branch_id=user_branch_id)
            | Q(origin_branch_id=user_branch_id, current_branch__isnull=True)
        )

    if request.method == 'POST':
        name = (request.POST.get('name') or '').strip() or f"Ruta Urbana {timezone.localdate().strftime('%d/%m/%Y')}"
        route_date = request.POST.get('route_date') or timezone.localdate().isoformat()
        origin_branch_id = (request.POST.get('origin_branch') or '').strip()
        to_branch_id = (request.POST.get('to_branch') or '').strip()
        driver_id = (request.POST.get('driver') or '').strip()
        vehicle_id = (request.POST.get('vehicle') or '').strip()
        enforce_piece_scan = request.POST.get('enforce_piece_scan') == '1'

        if user_branch_id:
            branch = Branch.objects.filter(pk=user_branch_id).first() or branches.first()
        else:
            branch = (
                Branch.objects.filter(pk=int(origin_branch_id)).first()
                if origin_branch_id.isdigit()
                else None
            ) or branches.first()
        to_branch = (
            Branch.objects.filter(pk=int(to_branch_id), active=True).first()
            if to_branch_id.isdigit()
            else None
        )
        driver = (
            drivers.filter(pk=int(driver_id)).first()
            if driver_id.isdigit()
            else None
        )
        vehicle = (
            vehicles.filter(pk=int(vehicle_id)).first()
            if vehicle_id.isdigit()
            else None
        )
        shipment_ids = [int(sid) for sid in request.POST.getlist('shipment_ids') if str(sid).strip().isdigit()]
        confirmed_piece_ids = {int(pid) for pid in request.POST.getlist('piece_ids') if str(pid).strip().isdigit()}

        if not shipment_ids:
            messages.error(request, 'Debes seleccionar al menos un envío para crear la ruta.')
            return redirect('logistics:route_create')
        if not driver:
            messages.error(request, 'Debes asignar un Conductor responsable para crear la ruta.')
            return redirect('logistics:route_create')

        selected_shipments = list(pending_shipments_qs.filter(pk__in=shipment_ids))
        if not selected_shipments:
            messages.error(request, 'Los envíos seleccionados ya no están disponibles en depósito.')
            return redirect('logistics:route_create')

        from django.core.exceptions import ValidationError
        from logistics.models import ShipmentPiece
        from logistics.services.custody import create_dispatch_manifest, recommend_next_hop_for_shipment

        if enforce_piece_scan:
            if not driver:
                messages.error(request, 'Debes seleccionar un Conductor para despachar la ruta y su manifiesto.')
                return redirect('logistics:route_create')

            grouped_by_hop = {}
            mismatched = []
            for s in selected_shipments:
                rec = recommend_next_hop_for_shipment(branch, s.destination_branch)
                expected_hop = rec.get('next_hop') or s.destination_branch
                if not expected_hop:
                    messages.error(request, f"No se pudo determinar la sucursal destino del tramo para {s.tracking_code}.")
                    return redirect('logistics:route_create')
                if to_branch and expected_hop.id != to_branch.id:
                    mismatched.append(f"{s.tracking_code} (va hacia {expected_hop.name})")
                grouped_by_hop.setdefault(expected_hop.id, (expected_hop, []))[1].append(s)

            if mismatched:
                messages.error(
                    request,
                    f"Destino incompatible con el tramo seleccionado ({to_branch.name}): {', '.join(mismatched)}.",
                )
                return redirect('logistics:route_create')

            missing_pieces = []
            for s in selected_shipments:
                active_pieces = [
                    p for p in s.pieces.all()
                    if p.status not in ('missing', 'damaged_rejected', 'delivered')
                ]
                for p in active_pieces:
                    if p.id not in confirmed_piece_ids:
                        missing_pieces.append(p.piece_code)
            if missing_pieces:
                messages.error(
                    request,
                    f"Candado de Carga (100% piezas): falta confirmar {', '.join(missing_pieces)}.",
                )
                return redirect('logistics:route_create')
        else:
            grouped_by_hop = {}

        try:
            with transaction.atomic():
                locked_ids = set(
                    Shipment.objects.select_for_update()
                    .filter(pk__in=[s.pk for s in selected_shipments], status__in=['created', 'assigned', 'at_relay_branch'])
                    .exclude(
                        pk__in=ShipmentLeg.objects.filter(
                            status__in=['pending_driver_check', 'in_transit', 'driver_arrived']
                        ).values_list('shipment_id', flat=True)
                    )
                    .values_list('pk', flat=True)
                )
                if len(locked_ids) != len(selected_shipments):
                    raise ValidationError('Uno o más envíos seleccionados ya fueron asignados a otra ruta.')

                manifests = []
                if enforce_piece_scan and branch and driver and grouped_by_hop:
                    ShipmentPiece.all_objects.filter(
                        shipment__in=selected_shipments,
                        id__in=confirmed_piece_ids,
                    ).exclude(status__in=['missing', 'damaged_rejected', 'delivered']).update(
                        status='loaded',
                        last_inspected_by=request.user,
                        last_inspected_at=timezone.now(),
                    )
                    for _, (hop_branch, hop_shipments) in grouped_by_hop.items():
                        m = create_dispatch_manifest(
                            from_branch=branch,
                            to_branch=hop_branch,
                            driver=driver,
                            vehicle=vehicle,
                            shipments=hop_shipments,
                            actor=request.user,
                            note=name,
                        )
                        manifests.append(m)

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
                    origin_ref = branch or ship.current_branch or ship.origin_branch
                    hop_branch = to_branch
                    hop_reason = ''
                    if not hop_branch and origin_ref and ship.destination_branch:
                        rec = recommend_next_hop_for_shipment(origin_ref, ship.destination_branch)
                        hop_branch = rec.get('next_hop') or ship.destination_branch
                        hop_reason = rec.get('reason') or ''
                    elif not hop_branch:
                        hop_branch = ship.destination_branch

                    RouteStop.objects.create(
                        tenant=request.tenant,
                        route=route,
                        shipment=ship,
                        target_branch=hop_branch,
                        sequence_order=idx,
                    )
                    if not manifests:
                        ship.assigned_driver = driver or ship.assigned_driver
                        ship.assigned_vehicle = vehicle or ship.assigned_vehicle
                        if ship.status == 'created':
                            ship.status = 'assigned'
                        ship.save()
                        desc_txt = f"Parada #{idx} asignada a {driver.display_name if driver else 'repartidor'}."
                        if hop_branch and ship.destination_branch and hop_branch.id != ship.destination_branch_id:
                            desc_txt += f" Tramo hacia Acopio {hop_branch.name} (destino final: {ship.destination_branch.name})."
                        elif hop_reason:
                            desc_txt += f" {hop_reason}"
                        ShipmentEvent.objects.create(
                            tenant=request.tenant,
                            shipment=ship,
                            status=ship.status,
                            title=f"Incluido en ruta {route.code}",
                            description=desc_txt,
                            location=ship.current_location or ship.origin_location,
                            location_label=branch.name if branch else ship.origin_address,
                            vehicle=route.vehicle,
                            create_by=request.user,
                        )
        except ValidationError as exc:
            msg = exc.messages[0] if hasattr(exc, 'messages') and exc.messages else str(exc)
            messages.error(request, msg)
            return redirect('logistics:route_create')

        manifest_lbl = ', '.join(m.code for m in manifests)
        if request.POST.get('auto_optimize') == '1':
            _run_tsp_for_route(route)
            extra = f" y Manifiesto(s) {manifest_lbl}" if manifest_lbl else ""
            messages.success(request, f"Ruta {route.code}{extra} creada y optimizada automáticamente con TSP.")
        else:
            extra = f" y Manifiesto(s) {manifest_lbl}" if manifest_lbl else ""
            messages.success(request, f"Ruta {route.code}{extra} creada con {len(selected_shipments)} parada(s).")
        return redirect('logistics:route_detail', pk=route.pk)

    preselected_origin_branch = (request.GET.get('origin_branch') or '').strip()
    pre_branch_id = int(preselected_origin_branch) if preselected_origin_branch.isdigit() else None
    if pre_branch_id:
        branch_drivers = drivers.filter(branch_id=pre_branch_id)
        branch_vehicles = vehicles.filter(home_branch_id=pre_branch_id)
        if branch_drivers.exists():
            drivers = branch_drivers
        if branch_vehicles.exists():
            vehicles = branch_vehicles

    from logistics.services.custody import recommend_next_hop_for_shipment
    pending_shipments = list(pending_shipments_qs)
    locked_origin = Branch.objects.filter(pk=user_branch_id).first() if user_branch_id else None
    for s in pending_shipments:
        ref_b = locked_origin or s.current_branch or s.origin_branch
        rec = recommend_next_hop_for_shipment(ref_b, s.destination_branch)
        s.recommended_next_hop = rec.get('next_hop') or s.destination_branch

    return render(request, 'routes/route_create.html', {
        'branches': branches,
        'target_branches': target_branches,
        'drivers': drivers,
        'vehicles': vehicles,
        'pending_shipments': pending_shipments,
        'today': timezone.localdate().isoformat(),
        'preselected_origin_branch': pre_branch_id or user_branch_id,
        'locked_origin_branch': locked_origin,
    })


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


@login_required
@tenant_required
@requires_functionality(('view_routes', 'optimize_routes', 'access_driver_app'))
def route_detail_view(request, pk):
    route = get_object_or_404(
        DeliveryRoute.objects.select_related('origin_branch', 'driver', 'vehicle'),
        pk=pk,
    )
    if not _route_allowed_for_user(request.user, route):
        messages.error(request, 'Solo puedes consultar rutas de tu propia sucursal.')
        return redirect('logistics:route_list')
    stops = list(
        route.stops.select_related(
            'shipment',
            'shipment__origin_branch',
            'shipment__destination_branch',
            'target_branch',
        ).order_by('sequence_order', 'id')
    )
    stops_json = _serialize_route_stops(stops)
    relay_points_json = _collect_route_relay_points(route, stops)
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
        'relay_points_json': relay_points_json,
        'depot_json': depot,
        'route_coords': route.get_route_coords_latlng(),
    })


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
