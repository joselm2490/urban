import logging
from decimal import Decimal, ROUND_HALF_UP
import requests
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from logistics.models.exchange_rate import ExchangeRate
from logistics.utils.decimal_utils import q2

logger = logging.getLogger(__name__)

CACHE_KEY_USD_RATE = 'urban:current_usd_rate_id'
CACHE_TTL_SECONDS = 900  # 15 minutes
DEFAULT_FALLBACK_RATE = Decimal('100.000000')


def _fetch_from_dolarapi(timeout=6):
    url = getattr(settings, 'USD_RATE_API_URL', 'https://ve.dolarapi.com/v1/dolares/oficial')
    resp = requests.get(url, timeout=timeout, headers={'User-Agent': 'UrbanLogisticsSaaS/1.0'})
    resp.raise_for_status()
    data = resp.json()
    val = data.get('promedio') or data.get('venta') or data.get('compra')
    if val and Decimal(str(val)) > 0:
        return Decimal(str(val)), 'BCV Oficial (DolarAPI)'
    return None, None


def _fetch_from_alcaravan(timeout=5):
    url = 'https://tasas.alcaravan.com.ve/api/tasas'
    resp = requests.get(url, timeout=timeout, headers={'User-Agent': 'UrbanLogisticsSaaS/1.0'})
    resp.raise_for_status()
    data = resp.json()
    monedas = (data.get('datos') or {}).get('monedas') or {}
    usd_info = monedas.get('USD') or monedas.get('BCV')
    if usd_info and usd_info.get('valor') and Decimal(str(usd_info['valor'])) > 0:
        return Decimal(str(usd_info['valor'])), 'BCV (Tasas Alcaraván)'
    return None, None


def sync_usd_rate(force=False):
    """
    Fetch the official daily USD -> Bs. (BCV) rate from external APIs and persist it.
    Primary: https://ve.dolarapi.com/v1/dolares/oficial
    Secondary: https://tasas.alcaravan.com.ve/api/tasas
    Returns (ExchangeRate instance, synced_from_api: bool).
    """
    today = timezone.localdate()
    existing_today = ExchangeRate.objects.filter(currency_code='USD', rate_date=today, active=True).first()
    if existing_today and not force:
        cache.set(CACHE_KEY_USD_RATE, existing_today.id, CACHE_TTL_SECONDS)
        return existing_today, False

    rate_val = None
    source_name = None
    for fetcher in (_fetch_from_dolarapi, _fetch_from_alcaravan):
        try:
            rate_val, source_name = fetcher()
            if rate_val and rate_val > 0:
                break
        except Exception as exc:
            logger.warning("Exchange rate fetch failed (%s): %s", fetcher.__name__, exc)

    if rate_val and rate_val > 0:
        obj, _ = ExchangeRate.objects.update_or_create(
            currency_code='USD',
            rate_date=today,
            defaults={
                'rate': rate_val.quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP),
                'source': source_name,
                'active': True,
            },
        )
        cache.set(CACHE_KEY_USD_RATE, obj.id, CACHE_TTL_SECONDS)
        return obj, True

    # Offline fallback: reuse latest known rate from DB or seed safe fallback
    latest = ExchangeRate.objects.filter(currency_code='USD', active=True).order_by('-rate_date', '-id').first()
    if latest:
        cache.set(CACHE_KEY_USD_RATE, latest.id, CACHE_TTL_SECONDS)
        return latest, False

    fallback = ExchangeRate.objects.create(
        currency_code='USD',
        rate_date=today,
        rate=DEFAULT_FALLBACK_RATE,
        source='Tasa Referencial Local (Offline)',
        active=True,
    )
    cache.set(CACHE_KEY_USD_RATE, fallback.id, CACHE_TTL_SECONDS)
    return fallback, False


def get_current_usd_rate(auto_sync=True):
    """Return active USD ExchangeRate object (cached for 15 min, auto-syncing daily)."""
    cached_id = cache.get(CACHE_KEY_USD_RATE)
    if cached_id:
        obj = ExchangeRate.objects.filter(pk=cached_id, active=True).first()
        if obj and obj.rate_date == timezone.localdate():
            return obj

    today = timezone.localdate()
    today_obj = ExchangeRate.objects.filter(currency_code='USD', rate_date=today, active=True).first()
    if today_obj:
        cache.set(CACHE_KEY_USD_RATE, today_obj.id, CACHE_TTL_SECONDS)
        return today_obj

    if auto_sync:
        obj, _ = sync_usd_rate(force=False)
        return obj

    latest = ExchangeRate.objects.filter(currency_code='USD', active=True).order_by('-rate_date', '-id').first()
    if latest:
        cache.set(CACHE_KEY_USD_RATE, latest.id, CACHE_TTL_SECONDS)
        return latest

    obj, _ = sync_usd_rate(force=False)
    return obj


def convert_usd_to_bs(amount_usd, rate_val=None) -> Decimal:
    """Convert a USD amount strictly to Bolívares (Bs.) rounded to 2 decimals (ROUND_HALF_UP)."""
    usd = q2(amount_usd)
    if rate_val is None:
        rate_obj = get_current_usd_rate(auto_sync=False)
        eff_rate = Decimal(str(rate_obj.rate)) if rate_obj else DEFAULT_FALLBACK_RATE
    else:
        eff_rate = Decimal(str(rate_val or '0'))
    if eff_rate <= 0:
        return Decimal('0.00')
    return (usd * eff_rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def recalculate_pending_shipments_bs(rate_obj=None) -> int:
    """
    Recalculate Bs. totals for all open (non-delivered, non-cancelled) shipments
    using the latest USD rate while keeping the USD quoted_price constant.
    """
    from logistics.models.shipment import Shipment

    if rate_obj is None:
        rate_obj = get_current_usd_rate(auto_sync=False)
    if not rate_obj or rate_obj.rate <= 0:
        return 0

    rate_dec = Decimal(str(rate_obj.rate))
    open_shipments = Shipment.all_objects.filter(
        status__in=['created', 'assigned', 'in_transit', 'at_destination_branch', 'out_for_delivery']
    )

    updated = 0
    with transaction.atomic():
        for ship in open_shipments.iterator(chunk_size=100):
            new_bs = convert_usd_to_bs(ship.quoted_price, rate_dec)
            if ship.exchange_rate_id != rate_obj.id or ship.quoted_price_bs != new_bs:
                Shipment.all_objects.filter(pk=ship.pk).update(
                    exchange_rate=rate_obj,
                    exchange_rate_value=rate_dec.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP),
                    quoted_price_bs=new_bs,
                )
                updated += 1
    return updated
