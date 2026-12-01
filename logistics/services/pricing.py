import math
from decimal import Decimal
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import Point
from django.contrib.gis.measure import D
from django.db.models import Q
from logistics.models import Branch, TariffRule
from logistics.services.routing import calculate_route
from logistics.utils.decimal_utils import q2

CM_TO_INCH = Decimal('0.39370')


def calculate_package_weights(
    real_weight_kg,
    length_cm=Decimal('0.00'),
    width_cm=Decimal('0.00'),
    height_cm=Decimal('0.00'),
    pieces_count=1,
    volumetric_divisor=5000,
):
    """
    Exact ZOOM Venezuela package weight calculation:
    - Volumetric Weight (IATA / National / Air): (L_cm * W_cm * H_cm) / 5000 (per piece * pieces)
    - Maritime Cubic Feet (prepared for International): ((L*0.3937)*(W*0.3937)*(H*0.3937)) / 1728
    - Billable Cubic Feet: ceil(ft3 * 2) / 2 (half-cubic-foot step, exact Zoom calc_pie_cubico())
    - Chargeable Weight: max(real_weight_kg, volumetric_weight_kg)
    """
    pieces = max(1, int(pieces_count or 1))
    real_w = max(Decimal('0.10'), q2(real_weight_kg))
    l_cm = max(Decimal('0.00'), q2(length_cm))
    w_cm = max(Decimal('0.00'), q2(width_cm))
    h_cm = max(Decimal('0.00'), q2(height_cm))
    divisor = Decimal(str(max(1, int(volumetric_divisor or 5000))))

    if l_cm > 0 and w_cm > 0 and h_cm > 0:
        vol_single = (l_cm * w_cm * h_cm) / divisor
        vol_w = q2(vol_single * Decimal(pieces))

        l_in = l_cm * CM_TO_INCH
        w_in = w_cm * CM_TO_INCH
        h_in = h_cm * CM_TO_INCH
        ft3_raw = float((l_in * w_in * h_in) / Decimal('1728')) * pieces
        cubic_feet = q2(ft3_raw)
        billable_cubic_feet = q2(math.ceil(ft3_raw * 2.0) / 2.0)
    else:
        vol_w = Decimal('0.00')
        cubic_feet = Decimal('0.00')
        billable_cubic_feet = Decimal('0.00')

    chargeable_w = max(real_w, vol_w)
    billing_basis = 'volumetric' if vol_w > real_w else 'real'

    return {
        'pieces_count': pieces,
        'real_weight_kg': real_w,
        'length_cm': l_cm,
        'width_cm': w_cm,
        'height_cm': h_cm,
        'volumetric_weight_kg': vol_w,
        'chargeable_weight_kg': chargeable_w,
        'billing_basis': billing_basis,
        'cubic_feet': cubic_feet,
        'billable_cubic_feet': billable_cubic_feet,
        'volumetric_divisor': int(divisor),
    }


def find_nearest_branch(tenant, lat, lng):
    """PostGIS geospatial query: find the closest active office for `tenant`."""
    ref_point = Point(float(lng), float(lat), srid=4326)
    qs = Branch.all_objects.filter(active=True)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    branch = qs.annotate(distance=Distance('location', ref_point)).order_by('distance').first()
    if not branch:
        return None
    dist_km = q2(Decimal(str(branch.distance.km))) if getattr(branch, 'distance', None) else Decimal('0.00')
    return {
        'branch': branch,
        'id': branch.id,
        'name': branch.name,
        'code': branch.code,
        'state': branch.state,
        'city': branch.city,
        'address': branch.address,
        'schedule_hours': branch.schedule_hours,
        'lat': branch.latitude,
        'lng': branch.longitude,
        'distance_km': dist_km,
    }


def search_offices(
    tenant=None,
    state='',
    city='',
    q='',
    service='',
    lat=None,
    lng=None,
    radius_km=None,
):
    """
    ZOOM-style Office Locator backed by PostGIS spatial filtering:
    Filters by tenant, state, city, keyword, service capability, and optional GPS radius in km.
    """
    qs = Branch.all_objects.select_related('tenant').filter(active=True, tenant__active=True)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    if state:
        qs = qs.filter(state__iexact=state.strip())
    if city:
        qs = qs.filter(city__icontains=city.strip())
    if q:
        term = q.strip()
        qs = qs.filter(
            Q(name__icontains=term)
            | Q(code__icontains=term)
            | Q(state__icontains=term)
            | Q(city__icontains=term)
            | Q(address__icontains=term)
        )
    if service == 'national':
        qs = qs.filter(supports_national=True)
    elif service == 'pickup':
        qs = qs.filter(supports_pickup=True)
    elif service == 'cod':
        qs = qs.filter(supports_cod=True)
    elif service == 'door_to_door':
        qs = qs.filter(supports_door_to_door=True)
    elif service == 'international':
        qs = qs.filter(supports_international=True)

    if lat is not None and lng is not None:
        ref_point = Point(float(lng), float(lat), srid=4326)
        if radius_km and float(radius_km) > 0:
            qs = qs.filter(location__distance_lte=(ref_point, D(km=float(radius_km))))
        qs = qs.annotate(distance=Distance('location', ref_point)).order_by('distance')
    else:
        qs = qs.order_by('-is_hub', 'state', 'city', 'name')

    return qs


def resolve_tariff_rule(tenant, service_level='standard'):
    qs = TariffRule.all_objects.filter(tenant=tenant, active=True)
    rule = qs.filter(service_level=service_level).first()
    if rule:
        return rule
    rule = qs.filter(is_default=True).first()
    if rule:
        return rule
    return qs.first()


def quote_shipment(
    tenant,
    origin_lat,
    origin_lng,
    dest_lat,
    dest_lng,
    weight_kg,
    service_level='standard',
    length_cm=Decimal('0.00'),
    width_cm=Decimal('0.00'),
    height_cm=Decimal('0.00'),
    pieces_count=1,
    package_type='merchandise',
    declared_value=Decimal('0.00'),
    payment_modality='prepaid',
    delivery_modality='door_to_door',
    shipping_scope='national',
):
    """
    ZOOM-inspired Dynamic Shipping Calculator:
    1. Computes real vs. volumetric weight (L*W*H/5000) & chargeable weight = max(real, vol).
    2. Computes real driving distance & ETA via OSRM + nearest office via PostGIS.
    3. Applies base rate, distance cost, chargeable weight cost, door-to-door fee,
       SPE protection/insurance on declared value, and COD surcharge (all strict 2 decimals).
    """
    rule = resolve_tariff_rule(tenant, service_level=service_level)
    divisor = rule.volumetric_divisor if rule else 5000

    weights = calculate_package_weights(
        real_weight_kg=weight_kg,
        length_cm=length_cm,
        width_cm=width_cm,
        height_cm=height_cm,
        pieces_count=pieces_count,
        volumetric_divisor=divisor,
    )

    route_info = calculate_route(origin_lat, origin_lng, dest_lat, dest_lng)
    distance_km = route_info['distance_km']
    chargeable_w = weights['chargeable_weight_kg']
    declared_dec = max(Decimal('0.00'), q2(declared_value))

    if rule:
        base_price = rule.base_price
        distance_cost = q2(distance_km * rule.price_per_km)
        weight_cost = q2(chargeable_w * rule.price_per_kg)
        multiplier = rule.express_multiplier
        freight_subtotal = max(rule.min_price, q2((base_price + distance_cost + weight_cost) * multiplier))
        ins_pct = rule.insurance_rate_pct
        cod_pct = rule.cod_surcharge_pct
        d2d_fee = rule.door_to_door_fee if delivery_modality == 'door_to_door' else Decimal('0.00')
        tariff_name = rule.name
    else:
        base_price = Decimal('3.50')
        distance_cost = q2(distance_km * Decimal('0.35'))
        weight_cost = q2(chargeable_w * Decimal('1.20'))
        multiplier = Decimal('1.00')
        freight_subtotal = max(Decimal('4.00'), q2(base_price + distance_cost + weight_cost))
        ins_pct = Decimal('2.00')
        cod_pct = Decimal('5.00')
        d2d_fee = Decimal('1.50') if delivery_modality == 'door_to_door' else Decimal('0.00')
        tariff_name = 'Tarifa Estándar Nacional'

    # SPE Protection / Insurance fee (ZOOM rule: mandatory on merchandise when declared > 0, optional on documents)
    insurance_fee = q2(declared_dec * (ins_pct / Decimal('100.00'))) if declared_dec > 0 else Decimal('0.00')

    # COD surcharge (Cobro en Destino)
    cod_fee = q2((freight_subtotal + d2d_fee) * (cod_pct / Decimal('100.00'))) if payment_modality == 'cod' else Decimal('0.00')

    total_price = q2(freight_subtotal + d2d_fee + insurance_fee + cod_fee)
    nearest_origin = find_nearest_branch(tenant, origin_lat, origin_lng)

    from logistics.services.currency import convert_usd_to_bs, get_current_usd_rate
    rate_obj = get_current_usd_rate(auto_sync=True)
    rate_val = Decimal(str(rate_obj.rate)) if (rate_obj and rate_obj.rate > 0) else Decimal('1.00')

    return {
        'tariff_rule': rule,
        'tariff_name': tariff_name,
        'shipping_scope': shipping_scope,
        'service_level': service_level,
        'payment_modality': payment_modality,
        'delivery_modality': delivery_modality,
        'package_type': package_type,
        'currency_symbol': tenant.currency_symbol if tenant else '$',
        'distance_km': distance_km,
        'duration_min': route_info['duration_min'],
        # Weights
        'pieces_count': weights['pieces_count'],
        'weight_kg': weights['real_weight_kg'],
        'length_cm': weights['length_cm'],
        'width_cm': weights['width_cm'],
        'height_cm': weights['height_cm'],
        'volumetric_weight_kg': weights['volumetric_weight_kg'],
        'chargeable_weight_kg': chargeable_w,
        'billing_basis': weights['billing_basis'],
        'cubic_feet': weights['cubic_feet'],
        'billable_cubic_feet': weights['billable_cubic_feet'],
        'volumetric_divisor': weights['volumetric_divisor'],
        # Cost breakdown (USD)
        'base_price': base_price,
        'distance_cost': distance_cost,
        'weight_cost': weight_cost,
        'multiplier': multiplier,
        'freight_subtotal': freight_subtotal,
        'door_to_door_fee': d2d_fee,
        'declared_value': declared_dec,
        'insurance_rate_pct': ins_pct,
        'insurance_fee': insurance_fee,
        'cod_surcharge_pct': cod_pct,
        'cod_fee': cod_fee,
        'total_price': total_price,
        # Live USD -> Bs. conversion (BCV)
        'exchange_rate_obj': rate_obj,
        'exchange_rate_value': rate_val,
        'exchange_rate_display': rate_obj.rate_display if rate_obj else '0,00',
        'exchange_rate_date': rate_obj.rate_date.strftime('%d/%m/%Y') if rate_obj else '',
        'exchange_rate_source': rate_obj.source if rate_obj else 'BCV',
        'freight_subtotal_bs': convert_usd_to_bs(freight_subtotal, rate_val),
        'door_to_door_fee_bs': convert_usd_to_bs(d2d_fee, rate_val),
        'insurance_fee_bs': convert_usd_to_bs(insurance_fee, rate_val),
        'cod_fee_bs': convert_usd_to_bs(cod_fee, rate_val),
        'total_price_bs': convert_usd_to_bs(total_price, rate_val),
        # Geometry & PostGIS
        'linestring': route_info['linestring'],
        'coords_latlng': route_info['coords_latlng'],
        'provider': route_info['provider'],
        'nearest_branch': nearest_origin,
    }
