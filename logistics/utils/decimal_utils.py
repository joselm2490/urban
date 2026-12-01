from decimal import Decimal, ROUND_HALF_UP, InvalidOperation


def q2(value) -> Decimal:
    """Strictly quantize monetary and metric values to 2 decimal places (ROUND_HALF_UP)."""
    if value is None or value == '':
        return Decimal('0.00')
    try:
        return Decimal(str(value).strip().replace(',', '.')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal('0.00')
