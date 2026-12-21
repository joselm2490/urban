import math
from decimal import Decimal
from logistics.utils.geo import GeoPoint as Point, haversine_km
from django.db.models import Q
from logistics.models import Branch, TariffRule
from logistics.services.routing import calculate_multi_waypoint_route, calculate_route
from logistics.utils.decimal_utils import q2


from .tables import (
    IVA_RATE_PCT,
    POSTAL_STAMP_MAX_WEIGHT_KG,
    POSTAL_STAMP_RATE_PCT,
    ZONE_LABELS,
    calculate_office_weight_freight,
    calculate_package_weights,
    determine_shipping_zone,
    resolve_tariff_rule,
    validate_declared_value,
)
from .geo import _haversine_km, find_nearest_branch, plan_multi_leg_hub_route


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
    delivery_modality='pickup_office',
    shipping_scope='national',
    origin_branch=None,
    dest_branch=None,
):
    """
    Weight-Only National Shipping Calculator (Retiro por Oficina, Zonas 1–5):
    1. Charges strictly by real weight in kilograms (no volumetric dimensions).
    2. Computes driving distance & ETA via OSRM + PostGIS nearest office.
    3. Determines National Zone (Zona 1–5, with Zona 5 for Edo. Nueva Esparta).
    4. Applies exact CONTADO / COD zonal weight brackets (+ per-extra-kg above 4 kg),
       Protección de Encomienda (2% on declared value), IVA (16%), and
       Franqueo Postal Obligatorio (8% on pre-tax base freight for shipments < 30 kg).
    """
    rule = resolve_tariff_rule(tenant, service_level=service_level)
    pieces = max(1, int(pieces_count or 1))
    real_w = max(Decimal('0.01'), q2(weight_kg))
    chargeable_w = real_w
    declared_dec = max(Decimal('0.00'), q2(declared_value))

    nearest_origin = find_nearest_branch(tenant, origin_lat, origin_lng)
    nearest_dest = find_nearest_branch(tenant, dest_lat, dest_lng)
    resolved_origin_branch = origin_branch or (nearest_origin['branch'] if nearest_origin else None)
    resolved_dest_branch = dest_branch or (nearest_dest['branch'] if nearest_dest else None)

    route_info = None
    if resolved_origin_branch and resolved_dest_branch and resolved_origin_branch.id != resolved_dest_branch.id:
        try:
            relay_plan = plan_multi_leg_hub_route(resolved_origin_branch, resolved_dest_branch)
            relay_waypoints = (relay_plan.get('waypoints_latlng') or [])[1:-1]
            if relay_waypoints:
                full_waypoints = [[float(origin_lat), float(origin_lng)]] + relay_waypoints + [[float(dest_lat), float(dest_lng)]]
                route_info = calculate_multi_waypoint_route(full_waypoints)
        except Exception:
            route_info = None

    if not route_info:
        route_info = calculate_route(origin_lat, origin_lng, dest_lat, dest_lng)
    distance_km = route_info['distance_km']

    zone_num, zone_label = determine_shipping_zone(
        distance_km=distance_km,
        origin_branch=resolved_origin_branch,
        dest_branch=resolved_dest_branch,
        origin_lat=origin_lat,
        origin_lng=origin_lng,
        dest_lat=dest_lat,
        dest_lng=dest_lng,
    )

    freight_info = calculate_office_weight_freight(
        weight_kg=chargeable_w,
        zone=zone_num,
        payment_modality=payment_modality,
    )

    ins_pct = rule.insurance_rate_pct if rule else Decimal('2.00')
    d2d_fee = (
        (rule.door_to_door_fee if rule else Decimal('1.50'))
        if delivery_modality == 'door_to_door'
        else Decimal('0.00')
    )
    tariff_name = f"Tarifa Nacional por Peso • {zone_label}"

    freight_subtotal = freight_info['freight_contado_usd']
    cod_fee = freight_info['cod_fee_usd']
    cod_pct = freight_info['cod_surcharge_pct']

    # Protección de Encomienda / Insurance fee on declared value
    insurance_fee = q2(declared_dec * (ins_pct / Decimal('100.00'))) if declared_dec > 0 else Decimal('0.00')

    # Official Venezuelan Fiscal & Postal Breakdown:
    # - Flete mostrado = freight_subtotal + d2d_fee + cod_fee
    # - Subtotal = Flete mostrado + Protección de Encomienda
    # - IVA (16%) = Subtotal * 16%
    # - Franqueo Postal Obligatorio (8%) = Flete BASE (CONTADO, sin IVA) * 8% for shipments < 30 kg
    # - Total = Subtotal + IVA + Franqueo Postal
    freight_total = q2(freight_subtotal + d2d_fee + cod_fee)
    subtotal = q2(freight_total + insurance_fee)
    iva_fee = q2(subtotal * (IVA_RATE_PCT / Decimal('100.00')))
    fpo_applicable = chargeable_w < POSTAL_STAMP_MAX_WEIGHT_KG
    postal_stamp_fee = (
        q2(freight_subtotal * (POSTAL_STAMP_RATE_PCT / Decimal('100.00')))
        if fpo_applicable
        else Decimal('0.00')
    )
    total_price = q2(subtotal + iva_fee + postal_stamp_fee)

    from logistics.services.currency import convert_usd_to_bs, get_current_usd_rate
    rate_obj = get_current_usd_rate(auto_sync=True)
    rate_val = Decimal(str(rate_obj.rate)) if (rate_obj and rate_obj.rate > 0) else Decimal('1.00')

    freight_subtotal_bs = convert_usd_to_bs(freight_subtotal, rate_val)
    d2d_fee_bs = convert_usd_to_bs(d2d_fee, rate_val)
    cod_fee_bs = convert_usd_to_bs(cod_fee, rate_val)
    freight_total_bs = q2(freight_subtotal_bs + d2d_fee_bs + cod_fee_bs)
    insurance_fee_bs = convert_usd_to_bs(insurance_fee, rate_val)
    subtotal_bs = q2(freight_total_bs + insurance_fee_bs)
    iva_fee_bs = q2(subtotal_bs * (IVA_RATE_PCT / Decimal('100.00')))
    postal_stamp_fee_bs = (
        q2(freight_subtotal_bs * (POSTAL_STAMP_RATE_PCT / Decimal('100.00')))
        if fpo_applicable
        else Decimal('0.00')
    )
    total_price_bs = q2(subtotal_bs + iva_fee_bs + postal_stamp_fee_bs)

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
        # Zone & Bracket
        'zone': zone_num,
        'zone_label': zone_label,
        'estimated_days_label': {
            1: '1 día hábil (24h)',
            2: '1 a 2 días hábiles',
            3: '2 a 3 días hábiles',
            4: '3 a 4 días hábiles',
            5: '3 a 5 días hábiles',
        }.get(zone_num, '2 a 3 días hábiles'),
        'weight_bracket_label': freight_info['weight_bracket_label'],
        'extra_kg_rate_usd': freight_info['extra_kg_rate_usd'],
        'fpo_applicable': fpo_applicable,
        # Weights (strictly real kg)
        'pieces_count': pieces,
        'weight_kg': real_w,
        'length_cm': Decimal('0.00'),
        'width_cm': Decimal('0.00'),
        'height_cm': Decimal('0.00'),
        'volumetric_weight_kg': Decimal('0.00'),
        'chargeable_weight_kg': chargeable_w,
        'billing_basis': 'real',
        'cubic_feet': Decimal('0.00'),
        'billable_cubic_feet': Decimal('0.00'),
        'volumetric_divisor': 5000,
        # Cost breakdown (USD)
        'base_price': freight_info['base_ref_usd'],
        'distance_cost': Decimal('0.00'),
        'weight_cost': freight_subtotal,
        'multiplier': Decimal('1.00'),
        'freight_subtotal': freight_subtotal,
        'freight_total': freight_total,
        'door_to_door_fee': d2d_fee,
        'declared_value': declared_dec,
        'insurance_rate_pct': ins_pct,
        'insurance_fee': insurance_fee,
        'cod_surcharge_pct': cod_pct,
        'cod_fee': cod_fee,
        'subtotal': subtotal,
        'iva_rate_pct': IVA_RATE_PCT,
        'iva_fee': iva_fee,
        'postal_stamp_rate_pct': POSTAL_STAMP_RATE_PCT if fpo_applicable else Decimal('0.00'),
        'postal_stamp_fee': postal_stamp_fee,
        'total_price': total_price,
        # Live USD -> Bs. conversion (BCV)
        'exchange_rate_obj': rate_obj,
        'exchange_rate_value': rate_val,
        'exchange_rate_display': rate_obj.rate_display if rate_obj else '0,00',
        'exchange_rate_date': rate_obj.rate_date.strftime('%d/%m/%Y') if rate_obj else '',
        'exchange_rate_source': rate_obj.source if rate_obj else 'BCV',
        'freight_subtotal_bs': freight_subtotal_bs,
        'freight_total_bs': freight_total_bs,
        'door_to_door_fee_bs': d2d_fee_bs,
        'insurance_fee_bs': insurance_fee_bs,
        'cod_fee_bs': cod_fee_bs,
        'subtotal_bs': subtotal_bs,
        'iva_fee_bs': iva_fee_bs,
        'postal_stamp_fee_bs': postal_stamp_fee_bs,
        'total_price_bs': total_price_bs,
        # Geometry & PostGIS
        'linestring': route_info['linestring'],
        'coords_latlng': route_info['coords_latlng'],
        'provider': route_info['provider'],
        'nearest_branch': nearest_origin,
    }
