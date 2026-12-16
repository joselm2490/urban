from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from django import template

register = template.Library()


@register.filter
def money(value, symbol='$'):
    try:
        dec = Decimal(str(value or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        formatted = f"{dec:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
        return f"{symbol}{formatted}"
    except (InvalidOperation, ValueError, TypeError):
        return f"{symbol}0,00"


@register.filter
def money_bs(value):
    try:
        dec = Decimal(str(value or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        formatted = f"{dec:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
        return f"Bs. {formatted}"
    except (InvalidOperation, ValueError, TypeError):
        return "Bs. 0,00"


@register.filter
def to_bs(usd_amount, rate_value):
    try:
        usd = Decimal(str(usd_amount or '0'))
        rate = Decimal(str(rate_value or '0'))
        dec = (usd * rate).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        formatted = f"{dec:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
        return f"Bs. {formatted}"
    except (InvalidOperation, ValueError, TypeError):
        return "Bs. 0,00"


@register.filter
def status_badge(status):
    styles = {
        'created': 'bg-slate-100 text-slate-700 border-slate-200',
        'assigned': 'bg-indigo-50 text-indigo-700 border-indigo-200',
        'in_transit': 'bg-sky-50 text-sky-700 border-sky-200',
        'at_relay_branch': 'bg-purple-50 text-purple-800 border-purple-200',
        'at_destination_branch': 'bg-teal-50 text-teal-800 border-teal-200',
        'out_for_delivery': 'bg-amber-50 text-amber-800 border-amber-200',
        'delivered': 'bg-emerald-50 text-emerald-700 border-emerald-200',
        'damaged_return': 'bg-rose-50 text-rose-800 border-rose-300',
        'returned_to_origin': 'bg-rose-100 text-rose-900 border-rose-300',
        'driver_arrived': 'bg-amber-50 text-amber-800 border-amber-300',
        'pending_driver_check': 'bg-indigo-50 text-indigo-800 border-indigo-300',
        'completed_with_issues': 'bg-amber-100 text-amber-900 border-amber-300',
        'received_ok': 'bg-emerald-50 text-emerald-700 border-emerald-200',
        'received_observation': 'bg-amber-50 text-amber-800 border-amber-200',
        'rejected_damaged': 'bg-rose-50 text-rose-800 border-rose-300',
        'damaged_rejected': 'bg-rose-100 text-rose-800 border-rose-300',
        'missing': 'bg-rose-100 text-rose-900 border-rose-400',
        'registered': 'bg-slate-100 text-slate-700 border-slate-200',
        'loaded': 'bg-indigo-50 text-indigo-700 border-indigo-200',
        'at_relay': 'bg-purple-50 text-purple-800 border-purple-200',
        'at_destination': 'bg-teal-50 text-teal-800 border-teal-200',
        'failed': 'bg-rose-50 text-rose-700 border-rose-200',
        'cancelled': 'bg-gray-100 text-gray-500 border-gray-200',
        'planned': 'bg-slate-100 text-slate-700 border-slate-200',
        'optimized': 'bg-violet-50 text-violet-700 border-violet-200',
        'in_progress': 'bg-sky-50 text-sky-700 border-sky-200',
        'completed': 'bg-emerald-50 text-emerald-700 border-emerald-200',
        'available': 'bg-emerald-50 text-emerald-700 border-emerald-200',
        'on_route': 'bg-sky-50 text-sky-700 border-sky-200',
        'maintenance': 'bg-amber-50 text-amber-800 border-amber-200',
        'draft': 'bg-amber-50 text-amber-800 border-amber-200',
        'paid': 'bg-emerald-50 text-emerald-700 border-emerald-200',
        'cancel': 'bg-rose-50 text-rose-700 border-rose-200',
        'principal': 'bg-amber-100 text-amber-900 border-amber-300',
        'primary': 'bg-teal-50 text-teal-800 border-teal-200',
        'secondary': 'bg-sky-50 text-sky-800 border-sky-200',
    }
    return styles.get(status, 'bg-slate-100 text-slate-700 border-slate-200')
