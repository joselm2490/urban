import json
from datetime import timedelta
from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.gis.geos import Point
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from logistics.decorators import requires_role, tenant_required
from logistics.models import Branch, Shipment, ShipmentEvent, TariffRule, User, Vehicle
from logistics.services.pdf_label import generate_shipping_label_pdf
from logistics.services.pricing import quote_shipment, validate_declared_value
from logistics.utils.audit_utils import append_history_log
from logistics.utils.decimal_utils import q2


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def shipment_list_view(request):
    qs = Shipment.objects.select_related('origin_branch', 'destination_branch', 'assigned_driver', 'assigned_vehicle')
    status_filter = request.GET.get('status', '').strip()
    q = request.GET.get('q', '').strip()

    if status_filter:
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(
            Q(tracking_code__icontains=q)
            | Q(external_reference__icontains=q)
            | Q(sender_name__icontains=q)
            | Q(recipient_name__icontains=q)
            | Q(recipient_document__icontains=q)
            | Q(destination_address__icontains=q)
        )

    return render(request, 'shipments/shipment_list.html', {
        'shipments': qs[:100],
        'status_filter': status_filter,
        'q': q,
        'status_choices': Shipment.STATUS_CHOICES,
    })


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def shipment_create_view(request):
    branches = list(Branch.objects.filter(active=True))
    tariffs = list(TariffRule.objects.filter(active=True))
    drivers = list(User.objects.filter(tenant=request.tenant, role='driver', is_active=True))
    vehicles = list(Vehicle.objects.filter(active=True))

    if request.method == 'POST':
        try:
            shipping_scope = request.POST.get('shipping_scope', 'national')
            if shipping_scope == 'international':
                messages.warning(request, 'Envíos Internacionales estará disponible próximamente. Selecciona Envío Nacional.')
                return redirect('logistics:shipment_create')

            origin_lat = float(request.POST.get('origin_lat'))
            origin_lng = float(request.POST.get('origin_lng'))
            dest_lat = float(request.POST.get('dest_lat'))
            dest_lng = float(request.POST.get('dest_lng'))

            weight_kg = q2(request.POST.get('weight_kg', '1.00'))
            pieces_count = max(1, int(request.POST.get('pieces_count', '1') or 1))
            service_level = request.POST.get('service_level', 'standard')
            payment_modality = request.POST.get('payment_modality', 'prepaid')
            delivery_modality = request.POST.get('delivery_modality', 'pickup_office')
            package_type = request.POST.get('package_type', 'merchandise')
            declared_value = q2(request.POST.get('declared_value', '0.00'))

            is_valid_val, val_err = validate_declared_value(declared_value, package_type=package_type)
            if not is_valid_val:
                messages.error(request, val_err)
                return redirect('logistics:shipment_create')

            origin_branch_id = request.POST.get('origin_branch') or None
            origin_branch = Branch.objects.filter(pk=origin_branch_id).first() if origin_branch_id else None
            dest_branch_id = request.POST.get('destination_branch') or None
            dest_branch = Branch.objects.filter(pk=dest_branch_id).first() if (delivery_modality == 'pickup_office' and dest_branch_id) else None
            if delivery_modality == 'pickup_office' and dest_branch and dest_branch.location:
                dest_lat = dest_branch.latitude
                dest_lng = dest_branch.longitude

            quote = quote_shipment(
                tenant=request.tenant,
                origin_lat=origin_lat,
                origin_lng=origin_lng,
                dest_lat=dest_lat,
                dest_lng=dest_lng,
                weight_kg=weight_kg,
                service_level=service_level,
                pieces_count=pieces_count,
                package_type=package_type,
                declared_value=declared_value,
                payment_modality=payment_modality,
                delivery_modality=delivery_modality,
                shipping_scope='national',
                origin_branch=origin_branch,
                dest_branch=dest_branch,
            )

            if not origin_branch and quote['nearest_branch']:
                origin_branch = quote['nearest_branch']['branch']
            driver_id = request.POST.get('assigned_driver') or None
            vehicle_id = request.POST.get('assigned_vehicle') or None
            driver = User.objects.filter(pk=driver_id, tenant=request.tenant, role='driver').first() if driver_id else None
            vehicle = Vehicle.objects.filter(pk=vehicle_id).first() if vehicle_id else None

            initial_status = 'assigned' if driver else 'created'
            eta_ts = timezone.now() + timedelta(minutes=quote['duration_min'])
            dest_addr = (
                f"Retiro en {dest_branch.name} — {dest_branch.address}"
                if (delivery_modality == 'pickup_office' and dest_branch)
                else (request.POST.get('destination_address', '').strip() or 'Destino seleccionado en mapa')
            )

            with transaction.atomic():
                shipment = Shipment.objects.create(
                    tenant=request.tenant,
                    external_reference=request.POST.get('external_reference', '').strip(),
                    status=initial_status,
                    shipping_scope='national',
                    payment_modality=payment_modality,
                    delivery_modality=delivery_modality,
                    package_type=package_type,
                    service_level=service_level,
                    sender_name=request.POST.get('sender_name', '').strip() or 'Cliente Taquilla',
                    sender_phone=request.POST.get('sender_phone', '').strip() or 'N/A',
                    sender_document=request.POST.get('sender_document', '').strip(),
                    recipient_name=request.POST.get('recipient_name', '').strip() or 'Destinatario',
                    recipient_phone=request.POST.get('recipient_phone', '').strip() or 'N/A',
                    recipient_document=request.POST.get('recipient_document', '').strip(),
                    recipient_email=request.POST.get('recipient_email', '').strip(),
                    origin_branch=origin_branch,
                    origin_address=request.POST.get('origin_address', '').strip() or (origin_branch.address if origin_branch else 'Origen en mapa'),
                    origin_location=Point(origin_lng, origin_lat, srid=4326),
                    destination_branch=dest_branch,
                    destination_address=dest_addr,
                    destination_location=Point(dest_lng, dest_lat, srid=4326),
                    current_location=Point(origin_lng, origin_lat, srid=4326),
                    description=request.POST.get('description', '').strip() or 'Encomienda Nacional',
                    pieces_count=pieces_count,
                    weight_kg=quote['weight_kg'],
                    length_cm=quote['length_cm'],
                    width_cm=quote['width_cm'],
                    height_cm=quote['height_cm'],
                    volumetric_weight_kg=quote['volumetric_weight_kg'],
                    chargeable_weight_kg=quote['chargeable_weight_kg'],
                    cubic_feet=quote['cubic_feet'],
                    declared_value=quote['declared_value'],
                    insurance_fee=quote['insurance_fee'],
                    cod_fee=quote['cod_fee'],
                    tariff_rule=quote['tariff_rule'],
                    quoted_price=quote['total_price'],
                    exchange_rate=quote['exchange_rate_obj'],
                    exchange_rate_value=quote['exchange_rate_value'],
                    quoted_price_bs=quote['total_price_bs'],
                    distance_km=quote['distance_km'],
                    estimated_duration_min=quote['duration_min'],
                    remaining_distance_km=quote['distance_km'],
                    remaining_eta_min=quote['duration_min'],
                    eta_timestamp=eta_ts,
                    route_geometry=quote['linestring'],
                    assigned_driver=driver,
                    assigned_vehicle=vehicle,
                    history_log=append_history_log('', 'Guía nacional creada y cotizada en taquilla', request.user),
                )

                ShipmentEvent.objects.create(
                    tenant=request.tenant,
                    shipment=shipment,
                    status='created',
                    title='Paquete recibido en taquilla',
                    description=(
                        f"Peso: {quote['weight_kg']} kg ({quote['weight_bracket_label']}) • "
                        f"{quote['zone_label']} • Total {quote['currency_symbol']}{quote['total_price']} "
                        f"({shipment.get_payment_modality_display()})."
                    ),
                    location=shipment.origin_location,
                    location_label=shipment.origin_address,
                )
                if driver:
                    ShipmentEvent.objects.create(
                        tenant=request.tenant,
                        shipment=shipment,
                        status='assigned',
                        title=f"Asignado a repartidor {driver.display_name}",
                        description=f"Vehículo: {vehicle}" if vehicle else "Pendiente por salida a ruta.",
                        location=shipment.origin_location,
                        location_label=shipment.origin_address,
                    )

            messages.success(request, f"Envío {shipment.tracking_code} creado exitosamente. Descarga tu guía PDF con QR.")
            return redirect('logistics:shipment_detail', pk=shipment.pk)
        except Exception as exc:
            messages.error(request, f"No se pudo registrar el envío: {exc}")

    branches_json = [
        {
            'id': b.id, 'name': b.name, 'code': b.code, 'state': b.state,
            'city': b.city, 'address': b.address, 'lat': b.latitude, 'lng': b.longitude,
            'supports_pickup': b.supports_pickup,
        }
        for b in branches if b.latitude and b.longitude
    ]

    return render(request, 'shipments/shipment_create.html', {
        'branches': branches,
        'branches_json': branches_json,
        'tariffs': tariffs,
        'drivers': drivers,
        'vehicles': vehicles,
    })


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def shipment_detail_view(request, pk):
    shipment = get_object_or_404(
        Shipment.objects.select_related('origin_branch', 'destination_branch', 'assigned_driver', 'assigned_vehicle', 'tariff_rule'),
        pk=pk,
    )
    events = shipment.events.all()
    drivers = User.objects.filter(tenant=request.tenant, role='driver', is_active=True)
    vehicles = Vehicle.objects.filter(active=True)
    tracking_url = request.build_absolute_uri(reverse('logistics:public_tracking_detail', args=[shipment.tracking_code]))

    return render(request, 'shipments/shipment_detail.html', {
        'shipment': shipment,
        'events': events,
        'drivers': drivers,
        'vehicles': vehicles,
        'tracking_url': tracking_url,
        'route_coords': shipment.get_route_coords_latlng(),
        'status_choices': Shipment.STATUS_CHOICES,
    })


@login_required
@tenant_required
def shipment_label_pdf_view(request, pk):
    shipment = get_object_or_404(Shipment.objects.select_related('tenant'), pk=pk)
    tracking_url = request.build_absolute_uri(reverse('logistics:public_tracking_detail', args=[shipment.tracking_code]))
    pdf_bytes = generate_shipping_label_pdf(shipment, tracking_url)
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'inline; filename="guia-{shipment.tracking_code}.pdf"'
    return response


@login_required
@tenant_required
def api_quote_shipment(request):
    """AJAX endpoint for live dynamic rate, volumetric weight, SPE insurance, COD, & OSRM routing."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)
    try:
        body = json.loads(request.body)
        package_type = body.get('package_type', 'merchandise')
        declared_value = q2(body.get('declared_value', '0.00'))
        is_valid_val, val_err = validate_declared_value(declared_value, package_type=package_type)
        if not is_valid_val:
            return JsonResponse({'success': False, 'error': val_err}, status=400)
        origin_branch_id = body.get('origin_branch_id')
        dest_branch_id = body.get('dest_branch_id')
        origin_branch = Branch.objects.filter(pk=origin_branch_id).first() if origin_branch_id else None
        dest_branch = Branch.objects.filter(pk=dest_branch_id).first() if dest_branch_id else None

        quote = quote_shipment(
            tenant=request.tenant,
            origin_lat=float(body['origin_lat']),
            origin_lng=float(body['origin_lng']),
            dest_lat=float(body['dest_lat']),
            dest_lng=float(body['dest_lng']),
            weight_kg=body.get('weight_kg', '1.00'),
            service_level=body.get('service_level', 'standard'),
            pieces_count=body.get('pieces_count', 1),
            package_type=package_type,
            declared_value=declared_value,
            payment_modality=body.get('payment_modality', 'prepaid'),
            delivery_modality=body.get('delivery_modality', 'pickup_office'),
            shipping_scope=body.get('shipping_scope', 'national'),
            origin_branch=origin_branch,
            dest_branch=dest_branch,
        )

        nearest = quote['nearest_branch']
        return JsonResponse({
            'success': True,
            'quote': {
                'tariff_name': quote['tariff_name'],
                'currency_symbol': quote['currency_symbol'],
                'distance_km': float(quote['distance_km']),
                'duration_min': quote['duration_min'],
                'zone': quote['zone'],
                'zone_label': quote['zone_label'],
                'weight_bracket_label': quote['weight_bracket_label'],
                'extra_kg_rate_usd': float(quote['extra_kg_rate_usd']),
                'fpo_applicable': quote['fpo_applicable'],
                'weight_kg': float(quote['weight_kg']),
                'volumetric_weight_kg': float(quote['volumetric_weight_kg']),
                'chargeable_weight_kg': float(quote['chargeable_weight_kg']),
                'billing_basis': quote['billing_basis'],
                'cubic_feet': float(quote['cubic_feet']),
                'billable_cubic_feet': float(quote['billable_cubic_feet']),
                'volumetric_divisor': quote['volumetric_divisor'],
                'base_price': float(quote['base_price']),
                'distance_cost': float(quote['distance_cost']),
                'weight_cost': float(quote['weight_cost']),
                'multiplier': float(quote['multiplier']),
                'freight_subtotal': float(quote['freight_subtotal']),
                'freight_total': float(quote['freight_total']),
                'door_to_door_fee': float(quote['door_to_door_fee']),
                'insurance_rate_pct': float(quote['insurance_rate_pct']),
                'insurance_fee': float(quote['insurance_fee']),
                'cod_surcharge_pct': float(quote['cod_surcharge_pct']),
                'cod_fee': float(quote['cod_fee']),
                'subtotal': float(quote['subtotal']),
                'iva_rate_pct': float(quote['iva_rate_pct']),
                'iva_fee': float(quote['iva_fee']),
                'postal_stamp_rate_pct': float(quote['postal_stamp_rate_pct']),
                'postal_stamp_fee': float(quote['postal_stamp_fee']),
                'total_price': float(quote['total_price']),
                'exchange_rate_value': float(quote['exchange_rate_value']),
                'exchange_rate_display': quote['exchange_rate_display'],
                'exchange_rate_date': quote['exchange_rate_date'],
                'exchange_rate_source': quote['exchange_rate_source'],
                'freight_subtotal_bs': float(quote['freight_subtotal_bs']),
                'freight_total_bs': float(quote['freight_total_bs']),
                'door_to_door_fee_bs': float(quote['door_to_door_fee_bs']),
                'insurance_fee_bs': float(quote['insurance_fee_bs']),
                'cod_fee_bs': float(quote['cod_fee_bs']),
                'subtotal_bs': float(quote['subtotal_bs']),
                'iva_fee_bs': float(quote['iva_fee_bs']),
                'postal_stamp_fee_bs': float(quote['postal_stamp_fee_bs']),
                'total_price_bs': float(quote['total_price_bs']),
                'provider': quote['provider'],
                'coords_latlng': quote['coords_latlng'],
                'nearest_branch': {
                    'id': nearest['id'],
                    'name': nearest['name'],
                    'code': nearest['code'],
                    'distance_km': float(nearest['distance_km']),
                } if nearest else None,
            },
        })
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=400)


@login_required
@tenant_required
@requires_role('company_admin', 'dispatcher')
def api_update_shipment_status(request, pk):
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido'}, status=405)

    shipment = get_object_or_404(Shipment, pk=pk)
    try:
        data = json.loads(request.body) if request.content_type == 'application/json' else request.POST
        new_status = data.get('status', shipment.status)
        driver_id = data.get('driver_id')
        vehicle_id = data.get('vehicle_id')
        note = (data.get('note') or '').strip()

        valid_statuses = {code for code, _ in Shipment.STATUS_CHOICES}
        if new_status not in valid_statuses:
            return JsonResponse({'success': False, 'error': 'Estado inválido.'}, status=400)

        with transaction.atomic():
            if driver_id:
                shipment.assigned_driver = User.objects.filter(pk=driver_id, tenant=request.tenant, role='driver').first()
            if vehicle_id:
                shipment.assigned_vehicle = Vehicle.objects.filter(pk=vehicle_id).first()

            old_display = shipment.get_status_display()
            shipment.status = new_status
            if new_status == 'delivered' and shipment.destination_location:
                shipment.current_location = shipment.destination_location
                shipment.remaining_distance_km = Decimal('0.00')
                shipment.remaining_eta_min = 0

            shipment.history_log = append_history_log(
                shipment.history_log,
                f"Estado actualizado: {old_display} -> {shipment.get_status_display()}",
                request.user,
            )
            shipment.save()

            ShipmentEvent.objects.create(
                tenant=request.tenant,
                shipment=shipment,
                status=new_status,
                title=f"Estado: {shipment.get_status_display()}",
                description=note or f"Actualizado por {request.user.display_name}.",
                location=shipment.current_location or shipment.origin_location,
                location_label=shipment.destination_address if new_status in ('delivered', 'at_destination_branch') else shipment.origin_address,
            )

        return JsonResponse({
            'success': True,
            'status': shipment.status,
            'status_display': shipment.get_status_display(),
            'message': f"Guía {shipment.tracking_code} actualizada a {shipment.get_status_display()}.",
        })
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=400)
