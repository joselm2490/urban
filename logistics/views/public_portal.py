import json
from decimal import Decimal
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import render
from logistics.decorators import ratelimit
from logistics.models import Branch, Organization, Shipment
from logistics.services.data_hygiene import ensure_data_hygiene_once
from logistics.services.pricing import quote_shipment, search_offices, validate_declared_value
from logistics.utils.decimal_utils import q2


def _urban_network_orgs_qs():
    """Return URBAN's primary logistics network organizations (excluding external SaaS rental tenants)."""
    ensure_data_hygiene_once()
    qs = Organization.objects.filter(active=True, organization_type='urban_network')
    if qs.exists():
        return qs
    return Organization.objects.filter(active=True)


def public_home_view(request):
    """
    Public ZOOM-inspired Landing Page (/).
    Strictly scoped to URBAN's own logistics network (own offices + affiliated franchise branches).
    External SaaS rental clients are completely isolated and never shown here.
    """
    net_orgs = _urban_network_orgs_qs()
    orgs = list(
        net_orgs.annotate(active_branches_count=Count('branchs', filter=Q(branchs__active=True)))
        .order_by('id')
    )
    active_branches_qs = Branch.all_objects.filter(active=True, tenant__in=net_orgs).order_by('city', 'name')
    home_branches = list(active_branches_qs)
    total_branches = len(home_branches)
    states = sorted({b.state.strip() for b in home_branches if (b.state or '').strip()})
    states_count = len(states)

    sample_shipments = list(
        Shipment.all_objects.select_related('tenant')
        .filter(tenant__in=net_orgs, status__in=['in_transit', 'at_relay_branch', 'out_for_delivery'])
        .order_by('id')[:4]
    )
    if len(sample_shipments) < 3:
        existing_ids = [s.id for s in sample_shipments]
        extra = list(
            Shipment.all_objects.select_related('tenant')
            .filter(tenant__in=net_orgs)
            .exclude(id__in=existing_ids)
            .order_by('-id')[: 4 - len(sample_shipments)]
        )
        sample_shipments.extend(extra)

    demo_tracking_code = sample_shipments[0].tracking_code if sample_shipments else 'EXP-00001'

    return render(request, 'public/home.html', {
        'orgs': orgs,
        'home_branches': home_branches,
        'states': states,
        'total_branches': total_branches,
        'states_count': states_count,
        'sample_shipments': sample_shipments,
        'demo_tracking_code': demo_tracking_code,
    })


def public_price_calculator_view(request):
    """
    Public ZOOM-inspired Price & Volumetric Weight Calculator (/cotizador/).
    Supports National Shipments (Prepaid & COD, Office Pickup & Door-to-Door, Document & Merchandise)
    and displays International (Air IATA /5000 & Maritime ft³) as 'Próximamente'.
    """
    orgs = list(_urban_network_orgs_qs().order_by('id'))
    selected_tenant_id = request.GET.get('tenant')
    selected_org = next((o for o in orgs if str(o.id) == str(selected_tenant_id)), orgs[0] if orgs else None)

    branches = list(
        Branch.all_objects.select_related('tenant')
        .filter(active=True, tenant__in=orgs)
        .order_by('tenant_id', 'city', 'name')
    )
    branches_json = [
        {
            'id': b.id,
            'tenant_id': b.tenant_id,
            'name': b.name,
            'code': b.code,
            'state': b.state,
            'city': b.city,
            'address': b.address,
            'schedule': b.schedule_hours,
            'supports_cod': b.supports_cod,
            'supports_pickup': b.supports_pickup,
            'lat': b.latitude,
            'lng': b.longitude,
        }
        for b in branches if b.latitude and b.longitude
    ]

    return render(request, 'public/price_calculator.html', {
        'orgs': orgs,
        'selected_org': selected_org,
        'branches_json': branches_json,
        'preselected_origin_branch': request.GET.get('origin_branch', ''),
    })


@ratelimit(key_prefix='public_quote', limit=40, period=60, methods=('POST',))
def api_public_quote(request):
    """Public JSON endpoint implementing ZOOM volumetric weight, SPE insurance, COD, and OSRM routing."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido.'}, status=405)
    try:
        body = json.loads(request.body)
        tenant_id = body.get('tenant_id')
        tenant = Organization.objects.filter(pk=tenant_id, active=True).first() or Organization.objects.filter(active=True).first()
        if not tenant:
            return JsonResponse({'success': False, 'error': 'No hay empresas activas configuradas.'}, status=404)

        shipping_scope = body.get('shipping_scope', 'national')
        package_type = body.get('package_type', 'merchandise')
        declared_value = q2(body.get('declared_value', '0.00'))
        is_valid_val, val_err = validate_declared_value(declared_value, package_type=package_type)
        if not is_valid_val:
            return JsonResponse({'success': False, 'error': val_err}, status=400)

        origin_lat = float(body['origin_lat'])
        origin_lng = float(body['origin_lng'])
        dest_lat = float(body['dest_lat'])
        dest_lng = float(body['dest_lng'])

        origin_branch_id = body.get('origin_branch_id')
        dest_branch_id = body.get('dest_branch_id')
        origin_branch = Branch.all_objects.filter(pk=origin_branch_id, active=True).first() if origin_branch_id else None
        dest_branch = Branch.all_objects.filter(pk=dest_branch_id, active=True).first() if dest_branch_id else None

        quote = quote_shipment(
            tenant=tenant,
            origin_lat=origin_lat,
            origin_lng=origin_lng,
            dest_lat=dest_lat,
            dest_lng=dest_lng,
            weight_kg=body.get('weight_kg', '1.00'),
            service_level=body.get('service_level', 'standard'),
            pieces_count=body.get('pieces_count', 1),
            package_type=package_type,
            declared_value=declared_value,
            payment_modality=body.get('payment_modality', 'prepaid'),
            delivery_modality=body.get('delivery_modality', 'pickup_office'),
            shipping_scope=shipping_scope,
            origin_branch=origin_branch,
            dest_branch=dest_branch,
        )

        nearest = quote['nearest_branch']
        return JsonResponse({
            'success': True,
            'quote': {
                'tenant_name': tenant.name,
                'tariff_name': quote['tariff_name'],
                'shipping_scope': quote['shipping_scope'],
                'currency_symbol': quote['currency_symbol'],
                'distance_km': float(quote['distance_km']),
                'duration_min': quote['duration_min'],
                'zone': quote['zone'],
                'zone_label': quote['zone_label'],
                'weight_bracket_label': quote['weight_bracket_label'],
                'extra_kg_rate_usd': float(quote['extra_kg_rate_usd']),
                'fpo_applicable': quote['fpo_applicable'],
                'pieces_count': quote['pieces_count'],
                'weight_kg': float(quote['weight_kg']),
                'length_cm': float(quote['length_cm']),
                'width_cm': float(quote['width_cm']),
                'height_cm': float(quote['height_cm']),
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
                'declared_value': float(quote['declared_value']),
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
                    'city': nearest['city'],
                    'distance_km': float(nearest['distance_km']),
                } if nearest else None,
            },
        })
    except Exception as exc:
        return JsonResponse({'success': False, 'error': str(exc)}, status=400)


def public_office_locator_view(request):
    """Public Office / Agency Locator strictly scoped to URBAN's own & affiliated network branches."""
    net_orgs = _urban_network_orgs_qs()
    orgs = list(net_orgs.order_by('name'))
    states = list(
        Branch.all_objects.filter(active=True, tenant__in=net_orgs)
        .values_list('state', flat=True)
        .distinct()
        .order_by('state')
    )
    offices = list(search_offices(tenant=orgs[0] if len(orgs) == 1 else None))
    if len(orgs) > 1:
        org_ids = {o.id for o in orgs}
        offices = [b for b in offices if b.tenant_id in org_ids]
    offices_json = [_serialize_office(b) for b in offices]

    return render(request, 'public/office_locator.html', {
        'orgs': orgs,
        'states': states,
        'offices': offices,
        'offices_json': offices_json,
    })


@ratelimit(key_prefix='public_offices', limit=60, period=60, methods=('GET',))
def api_public_offices(request):
    """AJAX PostGIS search endpoint for the public Office Locator (URBAN network only)."""
    net_orgs = _urban_network_orgs_qs()
    tenant_id = request.GET.get('tenant_id', '').strip()
    tenant = net_orgs.filter(pk=tenant_id).first() if tenant_id.isdigit() else (net_orgs.first() if net_orgs.count() == 1 else None)
    state = request.GET.get('state', '').strip()
    city = request.GET.get('city', '').strip()
    q = request.GET.get('q', '').strip()
    service = request.GET.get('service', '').strip()
    lat = request.GET.get('lat')
    lng = request.GET.get('lng')
    radius_km = request.GET.get('radius_km')

    try:
        lat_val = float(lat) if lat else None
        lng_val = float(lng) if lng else None
        rad_val = float(radius_km) if radius_km else None
    except ValueError:
        lat_val, lng_val, rad_val = None, None, None

    offices = list(search_offices(
        tenant=tenant, state=state, city=city, q=q,
        service=service, lat=lat_val, lng=lng_val, radius_km=rad_val,
    ))
    return JsonResponse({
        'success': True,
        'count': len(offices),
        'offices': [_serialize_office(b) for b in offices],
    })


def _serialize_office(b: Branch) -> dict:
    dist_km = None
    if getattr(b, 'distance', None) is not None:
        dist_km = float(q2(b.distance.km))
    return {
        'id': b.id,
        'tenant_id': b.tenant_id,
        'tenant_name': b.tenant.name,
        'tenant_prefix': b.tenant.code_prefix,
        'tenant_color': b.tenant.primary_color,
        'name': b.name,
        'code': b.code,
        'state': b.state,
        'city': b.city,
        'address': b.address,
        'phone': b.phone,
        'schedule_hours': b.schedule_hours,
        'is_hub': b.is_hub,
        'branch_level': b.branch_level,
        'branch_level_display': b.get_branch_level_display(),
        'is_collection_center': b.is_collection_center,
        'region': b.region,
        'region_display': b.get_region_display(),
        'parent_hub_name': b.parent_hub.name if b.parent_hub_id else '',
        'lat': b.latitude,
        'lng': b.longitude,
        'distance_km': dist_km,
        'services': b.services_list,
        'supports_cod': b.supports_cod,
        'supports_pickup': b.supports_pickup,
        'supports_door_to_door': b.supports_door_to_door,
        'supports_international': b.supports_international,
    }


def api_sync_exchange_rate(request):
    """Sync live official USD (BCV) rate from API and recalculate Bs. totals on open shipments."""
    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Método no permitido.'}, status=405)
    if not request.user.is_authenticated:
        return JsonResponse({'success': False, 'error': 'Autenticación requerida.'}, status=401)
    if not request.user.has_functionality('sync_exchange_rate'):
        return JsonResponse({'success': False, 'error': 'No tienes permisos para sincronizar la tasa cambiaria.'}, status=403)

    from logistics.services.currency import recalculate_pending_shipments_bs, sync_usd_rate
    rate_obj, from_api = sync_usd_rate(force=True)
    updated_count = recalculate_pending_shipments_bs(rate_obj)

    return JsonResponse({
        'success': True,
        'from_api': from_api,
        'rate': float(rate_obj.rate),
        'rate_display': rate_obj.rate_display,
        'rate_date': rate_obj.rate_date.strftime('%d/%m/%Y'),
        'source': rate_obj.source,
        'recalculated_shipments': updated_count,
        'message': (
            f"Tasa BCV actualizada a Bs. {rate_obj.rate_display} / $ ({rate_obj.source}). "
            f"Se recalcularon {updated_count} envío(s) en Bolívares."
        ),
    })
