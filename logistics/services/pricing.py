import math
from decimal import Decimal
from logistics.utils.geo import GeoPoint as Point, haversine_km
from django.db.models import Q
from logistics.models import Branch, TariffRule
from logistics.services.routing import calculate_multi_waypoint_route, calculate_route
from logistics.utils.decimal_utils import q2

CM_TO_INCH = Decimal('0.39370')
IVA_RATE_PCT = Decimal('16.00')
POSTAL_STAMP_RATE_PCT = Decimal('8.00')
POSTAL_STAMP_MAX_WEIGHT_KG = Decimal('30.00')
MIN_DECLARED_VALUE_USD = Decimal('10.00')
MAX_DECLARED_VALUE_USD = Decimal('5000.00')

ZONE_LABELS = {
    1: 'Zona 1 — Urbano y Gran Caracas',
    2: 'Zona 2 — Hasta 300 km',
    3: 'Zona 3 — Hasta 600 km',
    4: 'Zona 4 — Más de 600 km',
    5: 'Zona 5 — Estado Nueva Esparta',
}

# Official Retiro por Oficina weight-only tariff matrix (USD, excluding IVA & FPO)
# Index 0..4 corresponds to Zona 1..Zona 5
OFFICE_BASE_BRACKETS_CONTADO = [
    (Decimal('0.150'), 'De 0 a 150 g', (Decimal('2.19'), Decimal('2.47'), Decimal('2.91'), Decimal('3.20'), Decimal('3.45'))),
    (Decimal('0.250'), 'De 151 a 250 g', (Decimal('2.45'), Decimal('3.30'), Decimal('3.63'), Decimal('3.74'), Decimal('4.22'))),
    (Decimal('0.500'), 'De 251 a 500 g', (Decimal('2.99'), Decimal('4.26'), Decimal('4.52'), Decimal('4.65'), Decimal('5.48'))),
    (Decimal('1.000'), 'De 501 g a 1 kg', (Decimal('3.36'), Decimal('4.76'), Decimal('5.05'), Decimal('5.24'), Decimal('6.02'))),
    (Decimal('2.000'), 'De 1,01 a 2 kg', (Decimal('5.05'), Decimal('6.56'), Decimal('7.03'), Decimal('7.30'), Decimal('8.45'))),
    (Decimal('3.000'), 'De 2,01 a 3 kg', (Decimal('6.48'), Decimal('8.79'), Decimal('9.96'), Decimal('10.35'), Decimal('11.58'))),
    (Decimal('4.000'), 'De 3,01 a 4 kg', (Decimal('8.60'), Decimal('11.67'), Decimal('13.22'), Decimal('13.74'), Decimal('15.36'))),
]

OFFICE_BASE_BRACKETS_COD = [
    (Decimal('0.150'), 'De 0 a 150 g', (Decimal('2.30'), Decimal('2.60'), Decimal('3.06'), Decimal('3.37'), Decimal('3.64'))),
    (Decimal('0.250'), 'De 151 a 250 g', (Decimal('2.58'), Decimal('3.47'), Decimal('3.82'), Decimal('3.93'), Decimal('4.44'))),
    (Decimal('0.500'), 'De 251 a 500 g', (Decimal('3.15'), Decimal('4.49'), Decimal('4.76'), Decimal('4.90'), Decimal('5.77'))),
    (Decimal('1.000'), 'De 501 g a 1 kg', (Decimal('3.54'), Decimal('5.01'), Decimal('5.32'), Decimal('5.51'), Decimal('6.34'))),
    (Decimal('2.000'), 'De 1,01 a 2 kg', (Decimal('5.31'), Decimal('6.90'), Decimal('7.40'), Decimal('7.68'), Decimal('8.89'))),
    (Decimal('3.000'), 'De 2,01 a 3 kg', (Decimal('6.82'), Decimal('9.26'), Decimal('10.49'), Decimal('10.90'), Decimal('12.19'))),
    (Decimal('4.000'), 'De 3,01 a 4 kg', (Decimal('9.05'), Decimal('12.28'), Decimal('13.92'), Decimal('14.46'), Decimal('16.17'))),
]

# Progressive brackets above 4 kg: (prev_limit_kg, max_kg_or_None, label, prev_base_by_zone, rate_per_extra_kg_by_zone, ceiling_by_zone_or_None)
OFFICE_EXTRA_BRACKETS_CONTADO = [
    (
        Decimal('4.00'), Decimal('10.00'), 'De 4,01 a 10 kg',
        (Decimal('8.60'), Decimal('11.67'), Decimal('13.22'), Decimal('13.74'), Decimal('15.36')),
        (Decimal('1.42'), Decimal('2.19'), Decimal('2.49'), Decimal('2.67'), Decimal('3.30')),
        (Decimal('16.41'), Decimal('24.79'), Decimal('28.15'), Decimal('29.78'), Decimal('35.18')),
    ),
    (
        Decimal('10.00'), Decimal('20.00'), 'De 10,01 a 20 kg',
        (Decimal('16.41'), Decimal('24.79'), Decimal('28.15'), Decimal('29.78'), Decimal('35.18')),
        (Decimal('1.16'), Decimal('1.89'), Decimal('2.06'), Decimal('2.16'), Decimal('2.54')),
        (Decimal('27.74'), Decimal('43.68'), Decimal('48.73'), Decimal('51.41'), Decimal('60.62')),
    ),
    (
        Decimal('20.00'), Decimal('30.00'), 'De 20,01 a 30 kg',
        (Decimal('27.74'), Decimal('43.68'), Decimal('48.73'), Decimal('51.41'), Decimal('60.62')),
        (Decimal('1.13'), Decimal('1.75'), Decimal('2.06'), Decimal('2.16'), Decimal('2.55')),
        (Decimal('38.46'), Decimal('61.13'), Decimal('69.33'), Decimal('73.03'), Decimal('86.08')),
    ),
    (
        Decimal('30.00'), Decimal('50.00'), 'De 30,01 a 50 kg',
        (Decimal('38.46'), Decimal('61.13'), Decimal('69.33'), Decimal('73.03'), Decimal('86.08')),
        (Decimal('1.13'), Decimal('1.75'), Decimal('2.06'), Decimal('2.17'), Decimal('2.55')),
        (Decimal('59.89'), Decimal('96.24'), Decimal('110.53'), Decimal('116.53'), Decimal('136.99')),
    ),
    (
        Decimal('50.00'), Decimal('100.00'), 'De 50,01 a 100 kg',
        (Decimal('59.89'), Decimal('96.24'), Decimal('110.53'), Decimal('116.53'), Decimal('136.99')),
        (Decimal('0.90'), Decimal('1.18'), Decimal('1.43'), Decimal('1.61'), Decimal('2.21')),
        (Decimal('102.64'), Decimal('155.02'), Decimal('182.16'), Decimal('196.80'), Decimal('247.39')),
    ),
    (
        Decimal('100.00'), Decimal('200.00'), 'De 100,01 a 200 kg',
        (Decimal('102.64'), Decimal('155.02'), Decimal('182.16'), Decimal('196.80'), Decimal('247.39')),
        (Decimal('0.59'), Decimal('0.81'), Decimal('0.99'), Decimal('1.11'), Decimal('1.57')),
        (Decimal('159.07'), Decimal('235.85'), Decimal('280.96'), Decimal('307.95'), Decimal('404.23')),
    ),
    (
        Decimal('200.00'), None, 'Más de 200 kg',
        (Decimal('159.07'), Decimal('235.85'), Decimal('280.96'), Decimal('307.95'), Decimal('404.23')),
        (Decimal('0.46'), Decimal('0.68'), Decimal('0.84'), Decimal('0.94'), Decimal('1.33')),
        None,
    ),
]

OFFICE_EXTRA_BRACKETS_COD = [
    (
        Decimal('4.00'), Decimal('10.00'), 'De 4,01 a 10 kg',
        (Decimal('9.05'), Decimal('12.28'), Decimal('13.92'), Decimal('14.46'), Decimal('16.17')),
        (Decimal('1.42'), Decimal('2.30'), Decimal('2.62'), Decimal('2.81'), Decimal('3.48')),
        (Decimal('17.58'), Decimal('26.10'), Decimal('29.63'), Decimal('34.31'), Decimal('37.03')),
    ),
    (
        Decimal('10.00'), Decimal('20.00'), 'De 10,01 a 20 kg',
        (Decimal('17.58'), Decimal('26.10'), Decimal('29.63'), Decimal('34.31'), Decimal('37.03')),
        (Decimal('1.16'), Decimal('1.99'), Decimal('2.17'), Decimal('2.28'), Decimal('2.68')),
        (Decimal('29.20'), Decimal('45.97'), Decimal('51.29'), Decimal('54.12'), Decimal('63.81')),
    ),
    (
        Decimal('20.00'), Decimal('30.00'), 'De 20,01 a 30 kg',
        (Decimal('29.20'), Decimal('45.97'), Decimal('51.29'), Decimal('54.12'), Decimal('63.81')),
        (Decimal('1.13'), Decimal('1.84'), Decimal('2.17'), Decimal('2.28'), Decimal('2.68')),
        (Decimal('40.48'), Decimal('64.34'), Decimal('72.98'), Decimal('76.87'), Decimal('90.61')),
    ),
    (
        Decimal('30.00'), Decimal('50.00'), 'De 30,01 a 50 kg',
        (Decimal('40.48'), Decimal('64.34'), Decimal('72.98'), Decimal('76.87'), Decimal('90.61')),
        (Decimal('1.13'), Decimal('1.84'), Decimal('2.17'), Decimal('2.28'), Decimal('2.68')),
        (Decimal('63.04'), Decimal('101.31'), Decimal('116.35'), Decimal('122.66'), Decimal('144.20')),
    ),
    (
        Decimal('50.00'), Decimal('100.00'), 'De 50,01 a 100 kg',
        (Decimal('63.04'), Decimal('101.31'), Decimal('116.35'), Decimal('122.66'), Decimal('144.20')),
        (Decimal('0.90'), Decimal('1.24'), Decimal('1.51'), Decimal('1.69'), Decimal('2.32')),
        (Decimal('108.04'), Decimal('163.18'), Decimal('191.75'), Decimal('207.16'), Decimal('260.41')),
    ),
    (
        Decimal('100.00'), Decimal('200.00'), 'De 100,01 a 200 kg',
        (Decimal('108.04'), Decimal('163.18'), Decimal('191.75'), Decimal('207.16'), Decimal('260.41')),
        (Decimal('0.59'), Decimal('0.85'), Decimal('1.04'), Decimal('1.17'), Decimal('1.65')),
        (Decimal('167.44'), Decimal('248.26'), Decimal('295.75'), Decimal('324.16'), Decimal('425.51')),
    ),
    (
        Decimal('200.00'), None, 'Más de 200 kg',
        (Decimal('167.44'), Decimal('248.26'), Decimal('295.75'), Decimal('324.16'), Decimal('425.51')),
        (Decimal('0.46'), Decimal('0.72'), Decimal('0.88'), Decimal('0.99'), Decimal('1.40')),
        None,
    ),
]


def _is_nueva_esparta_point(lat=None, lng=None, branch=None) -> bool:
    """Detect whether a branch or coordinate belongs to Estado Nueva Esparta (Isla de Margarita)."""
    if branch is not None:
        text = f"{getattr(branch, 'state', '')} {getattr(branch, 'city', '')} {getattr(branch, 'name', '')}".lower()
        if any(k in text for k in ('nueva esparta', 'nva. esparta', 'margarita', 'porlamar', 'pampatar', 'asuncion')):
            return True
    if lat is not None and lng is not None:
        try:
            f_lat, f_lng = float(lat), float(lng)
            if 10.75 <= f_lat <= 11.20 and -64.50 <= f_lng <= -63.70:
                return True
        except (TypeError, ValueError):
            pass
    return False


def determine_shipping_zone(
    distance_km,
    origin_branch=None,
    dest_branch=None,
    origin_lat=None,
    origin_lng=None,
    dest_lat=None,
    dest_lng=None,
):
    """
    Determine Venezuelan National Shipping Zone (1..5):
    - Zona 5: Any shipment to or from Estado Nueva Esparta (Margarita).
    - Zona 1: Urban / Gran Caracas (<= 50 km).
    - Zona 2: Up to 300 km.
    - Zona 3: Up to 600 km.
    - Zona 4: Over 600 km.
    """
    if (
        _is_nueva_esparta_point(origin_lat, origin_lng, origin_branch)
        or _is_nueva_esparta_point(dest_lat, dest_lng, dest_branch)
    ):
        return 5, ZONE_LABELS[5]

    dist = q2(distance_km)
    if dist <= Decimal('50.00'):
        return 1, ZONE_LABELS[1]
    if dist <= Decimal('300.00'):
        return 2, ZONE_LABELS[2]
    if dist <= Decimal('600.00'):
        return 3, ZONE_LABELS[3]
    return 4, ZONE_LABELS[4]


def _lookup_office_freight(weight_kg: Decimal, zone_idx: int, is_cod: bool):
    """Lookup exact weight-only USD freight from the Retiro por Oficina matrix."""
    base_table = OFFICE_BASE_BRACKETS_COD if is_cod else OFFICE_BASE_BRACKETS_CONTADO
    for max_w, label, prices in base_table:
        if weight_kg <= max_w:
            return prices[zone_idx], label, Decimal('0.00'), Decimal('0.00')

    extra_table = OFFICE_EXTRA_BRACKETS_COD if is_cod else OFFICE_EXTRA_BRACKETS_CONTADO
    for prev_limit, max_w, label, prev_bases, extra_rates, ceilings in extra_table:
        if max_w is None or weight_kg <= max_w:
            base_val = prev_bases[zone_idx]
            rate_val = extra_rates[zone_idx]
            if max_w is not None and ceilings is not None and weight_kg == max_w:
                return ceilings[zone_idx], label, base_val, rate_val
            extra_kg = weight_kg - prev_limit
            computed = q2(base_val + (extra_kg * rate_val))
            if ceilings is not None and computed > ceilings[zone_idx]:
                computed = ceilings[zone_idx]
            return computed, label, base_val, rate_val

    last = extra_table[-1]
    extra_kg = weight_kg - last[0]
    return q2(last[3][zone_idx] + extra_kg * last[4][zone_idx]), last[2], last[3][zone_idx], last[4][zone_idx]


def calculate_office_weight_freight(weight_kg, zone: int, payment_modality: str = 'prepaid'):
    """
    Calculate weight-only Retiro por Oficina freight in USD for CONTADO and COD.
    Uses strictly real weight in kg (no volumetric weight).
    """
    w = max(Decimal('0.01'), q2(weight_kg))
    z = min(5, max(1, int(zone)))
    z_idx = z - 1

    contado_usd, bracket_label, base_ref, extra_rate = _lookup_office_freight(w, z_idx, is_cod=False)
    if payment_modality == 'cod':
        total_freight_usd, _, _, _ = _lookup_office_freight(w, z_idx, is_cod=True)
        cod_fee_usd = max(Decimal('0.00'), q2(total_freight_usd - contado_usd))
        cod_pct = q2((cod_fee_usd / contado_usd) * Decimal('100.00')) if contado_usd > 0 else Decimal('0.00')
    else:
        total_freight_usd = contado_usd
        cod_fee_usd = Decimal('0.00')
        cod_pct = Decimal('0.00')

    return {
        'zone': z,
        'zone_label': ZONE_LABELS[z],
        'weight_kg': w,
        'weight_bracket_label': bracket_label,
        'freight_contado_usd': contado_usd,
        'freight_total_usd': total_freight_usd,
        'cod_fee_usd': cod_fee_usd,
        'cod_surcharge_pct': cod_pct,
        'base_ref_usd': base_ref if base_ref > 0 else contado_usd,
        'extra_kg_rate_usd': extra_rate,
    }


def validate_declared_value(declared_value, package_type='merchandise'):
    """
    Validate ZOOM-aligned declared value bounds ($10.00 min — $5,000.00 max USD).
    Returns (is_valid: bool, error_message: str | None).
    """
    val = q2(declared_value)
    if package_type == 'document' and val == Decimal('0.00'):
        return True, None
    if val < MIN_DECLARED_VALUE_USD or val > MAX_DECLARED_VALUE_USD:
        from logistics.services.currency import convert_usd_to_bs, get_current_usd_rate
        rate_obj = get_current_usd_rate(auto_sync=True)
        rate_val = Decimal(str(rate_obj.rate)) if (rate_obj and rate_obj.rate > 0) else Decimal('1.00')
        min_bs = math.ceil(float(convert_usd_to_bs(MIN_DECLARED_VALUE_USD, rate_val)))
        max_bs = convert_usd_to_bs(MAX_DECLARED_VALUE_USD, rate_val)
        min_bs_str = f"{min_bs:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
        max_bs_str = f"{max_bs:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
        return False, (
            f"El valor mínimo que puede declarar al asegurar su envío es de $10.00 (Bs. {min_bs_str}) "
            f"y el máximo permitido es de $5.000,00 (Bs. {max_bs_str})."
        )
    return True, None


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
    """Find the closest active office for `tenant` using Haversine."""
    qs = Branch.all_objects.filter(active=True)
    if tenant is not None:
        qs = qs.filter(tenant=tenant)
    branch = None
    best_dist = None
    for b in qs:
        if not b.location:
            continue
        d_km = haversine_km(lat, lng, b.latitude, b.longitude)
        if best_dist is None or d_km < best_dist:
            best_dist = d_km
            branch = b
    if not branch:
        return None
    dist_km = best_dist if best_dist is not None else Decimal('0.00')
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
    qs = Branch.all_objects.select_related('tenant', 'parent_hub').filter(active=True, tenant__active=True)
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
        from django.db.models import Case, IntegerField, Value, When
        ref_lat, ref_lng = float(lat), float(lng)
        max_km = float(radius_km) if radius_km and float(radius_km) > 0 else None
        scored = []
        for b in qs:
            if not b.location:
                continue
            d_km = _haversine_km(ref_lat, ref_lng, b.latitude, b.longitude)
            if max_km is not None and d_km > max_km:
                continue
            scored.append((d_km, b.pk))
        scored.sort(key=lambda item: item[0])
        ordered_pks = [pk for _, pk in scored]
        if not ordered_pks:
            return Branch.all_objects.none()
        ordering = Case(
            *[When(pk=pk, then=Value(idx)) for idx, pk in enumerate(ordered_pks)],
            output_field=IntegerField(),
        )
        return qs.filter(pk__in=ordered_pks).order_by(ordering)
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


def _haversine_km(lat1, lng1, lat2, lng2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return r * 2.0 * math.asin(math.sqrt(a))


def plan_multi_leg_hub_route(origin_branch, dest_branch):
    """
    Build a realistic multi-leg Hub & Spoke relay plan between `origin_branch` and `dest_branch`
    so a single vehicle NEVER drives 600-800+ km end-to-end when intermediate Distribution Centers
    (Principal / Primaria) exist along the corridor (e.g. Caracas -> Valencia -> Barquisimeto -> Maracaibo).
    """
    if not origin_branch or not dest_branch:
        return {'legs': [], 'relay_branch_ids': [], 'summary': '', 'total_legs': 0}

    if origin_branch.id == dest_branch.id:
        return {'legs': [], 'relay_branch_ids': [], 'summary': 'Origen y destino en la misma oficina.', 'total_legs': 0}

    def _level_tag(b):
        if b.branch_level == 'principal':
            return 'Principal'
        if b.branch_level == 'primary':
            return 'Distribuidor'
        return 'Sucursal'

    def _leg_dict(num, a, b, role_label):
        # Road distance approximation (~1.25x geodesic) for realistic per-leg km
        geo_km = _haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)
        road_km = float(q2(Decimal(str(geo_km * 1.25))))
        return {
            'leg_number': num,
            'from_id': a.id,
            'from_name': a.name,
            'from_city': a.city,
            'from_code': a.code,
            'from_level': a.branch_level,
            'from_level_label': _level_tag(a),
            'to_id': b.id,
            'to_name': b.name,
            'to_city': b.city,
            'to_code': b.code,
            'to_level': b.branch_level,
            'to_level_label': _level_tag(b),
            'distance_km': road_km,
            'role_label': role_label,
        }

    # Check if direct Secondary -> Secondary in same state <= 60 km (without closer hub)
    if origin_branch.branch_level == 'secondary' and dest_branch.branch_level == 'secondary':
        eval_info = origin_branch.evaluate_hub_and_spoke_route(dest_branch)
        if eval_info['is_direct']:
            leg = _leg_dict(1, origin_branch, dest_branch, 'Envío Directo (Mismo Estado ≤ 60 km)')
            return {
                'legs': [leg],
                'relay_branch_ids': [],
                'summary': eval_info['reason'],
                'total_legs': 1,
            }

    # Resolve entry hub (start_hub) and exit hub (end_hub)
    if origin_branch.branch_level in ('principal', 'primary'):
        start_hub = origin_branch
    else:
        start_hub = origin_branch.parent_hub or origin_branch.find_nearest_distribution_center()[0]

    if dest_branch.branch_level in ('principal', 'primary'):
        end_hub = dest_branch
    else:
        near_dest_hub, _ = dest_branch.find_nearest_distribution_center(max_km=Decimal('50.00'))
        end_hub = near_dest_hub or dest_branch.parent_hub or dest_branch.find_nearest_distribution_center()[0]

    if not start_hub or not end_hub:
        leg = _leg_dict(1, origin_branch, dest_branch, 'Envío Directo')
        return {'legs': [leg], 'relay_branch_ids': [], 'summary': 'Ruta directa.', 'total_legs': 1}

    # Dijkstra across all active Distribution Centers (Principal + Primaria) of the tenant
    # Penalizes long single-vehicle legs (d^1.6 for <=360km, d^2.2 for >360km) to favor intermediate hubs
    hubs = list(
        Branch.all_objects.filter(
            tenant_id=origin_branch.tenant_id,
            active=True,
            branch_level__in=['principal', 'primary'],
        )
    )
    hub_by_id = {h.id: h for h in hubs if h.latitude is not None and h.longitude is not None}
    hub_path = [start_hub]

    if start_hub.id != end_hub.id and start_hub.id in hub_by_id and end_hub.id in hub_by_id:
        import heapq
        dist_cost = {hid: float('inf') for hid in hub_by_id}
        prev = {}
        dist_cost[start_hub.id] = 0.0
        pq = [(0.0, start_hub.id)]
        while pq:
            cur_c, u = heapq.heappop(pq)
            if cur_c > dist_cost[u]:
                continue
            if u == end_hub.id:
                break
            hu = hub_by_id[u]
            for v, hv in hub_by_id.items():
                if v == u:
                    continue
                d = _haversine_km(hu.latitude, hu.longitude, hv.latitude, hv.longitude)
                edge_w = (d ** 1.6) if d <= 360.0 else (d ** 2.2)
                nc = cur_c + edge_w
                if nc < dist_cost[v]:
                    dist_cost[v] = nc
                    prev[v] = u
                    heapq.heappush(pq, (nc, v))

        # Reconstruct hub chain
        chain = []
        cur = end_hub.id
        while cur is not None:
            chain.append(hub_by_id[cur])
            cur = prev.get(cur)
        chain.reverse()
        if chain and chain[0].id == start_hub.id:
            hub_path = chain
        else:
            hub_path = [start_hub, end_hub]

    # Assemble full ordered node sequence: [origin] + hub_path + [dest] (deduplicating adjacent)
    nodes = [origin_branch]
    for h in hub_path:
        if h.id != nodes[-1].id:
            nodes.append(h)
    if dest_branch.id != nodes[-1].id:
        nodes.append(dest_branch)

    legs = []
    for idx in range(len(nodes) - 1):
        a, b = nodes[idx], nodes[idx + 1]
        if idx == 0 and a.branch_level == 'secondary':
            role = 'Recolección Local → Distribuidor'
        elif idx == len(nodes) - 2 and b.branch_level == 'secondary':
            role = 'Distribución Última Milla → Sucursal'
        else:
            role = 'Relevo Troncal (Cambio de Unidad)'
        legs.append(_leg_dict(idx + 1, a, b, role))

    relay_ids = [n.id for n in nodes[1:-1]]
    if relay_ids:
        relay_names = " → ".join(n.city for n in nodes[1:-1])
        summary = (
            f"Ruta optimizada en {len(legs)} tramos con relevo en Centros de Distribución ({relay_names}) "
            f"para acortar el recorrido de cada vehículo."
        )
    else:
        summary = f"Ruta directa en 1 tramo entre {origin_branch.city} y {dest_branch.city}."

    total_road_km = sum(l['distance_km'] for l in legs)
    is_insular = (
        getattr(origin_branch, 'region', '') == 'insular'
        or getattr(dest_branch, 'region', '') == 'insular'
    )
    if is_insular:
        est_days_label = '3 a 5 días hábiles'
    elif len(legs) == 1 and total_road_km <= 80:
        est_days_label = '1 día hábil (24h)'
    elif len(legs) <= 2 and total_road_km <= 350:
        est_days_label = '1 a 2 días hábiles'
    elif len(legs) <= 3 and total_road_km <= 650:
        est_days_label = '2 a 3 días hábiles'
    else:
        est_days_label = '3 a 4 días hábiles'

    return {
        'legs': legs,
        'relay_branch_ids': relay_ids,
        'waypoints_latlng': [[n.latitude, n.longitude] for n in nodes if n.latitude is not None and n.longitude is not None],
        'summary': summary,
        'total_legs': len(legs),
        'estimated_days_label': est_days_label,
    }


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
