import re


def normalize_ve_phone(raw: str) -> str:
    """
    Normalize Venezuelan phone numbers to the canonical 'XXXX-XXXXXXX' format
    (e.g., '04123344556' -> '0412-3344556', '0243-232-4455' -> '0243-2324455',
    '+58 412 3344556' -> '0412-3344556').
    Leaves empty / N/A values clean and preserves non-VE international numbers.
    """
    text = (raw or '').strip()
    if not text or text.upper() in ('N/A', 'NA', '—', '-'):
        return ''

    digits = re.sub(r'\D', '', text)
    if not digits:
        return ''

    # +58 / 58 international prefix (12 digits: 58 + 10-digit national number)
    if digits.startswith('58') and len(digits) == 12:
        digits = '0' + digits[2:]
    elif digits.startswith('0058') and len(digits) == 14:
        digits = '0' + digits[4:]
    # Missing leading 0 on 10-digit Venezuelan mobile/landline (e.g. 4123344556 / 2125550199)
    elif len(digits) == 10 and digits[0] in ('2', '4'):
        digits = '0' + digits

    # Standard 11-digit Venezuelan phone: 04XX or 02XX + 7 digits
    if len(digits) == 11 and digits[0] == '0' and digits[1] in ('2', '4'):
        return f"{digits[:4]}-{digits[4:]}"

    return text
