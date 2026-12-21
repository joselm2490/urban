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




def resolve_tariff_rule(tenant, service_level='standard'):
    qs = TariffRule.all_objects.filter(tenant=tenant, active=True)
    rule = qs.filter(service_level=service_level).first()
    if rule:
        return rule
    rule = qs.filter(is_default=True).first()
    if rule:
        return rule
    return qs.first()


