"""Small display/search helpers shared by the ops console endpoints."""
from decimal import Decimal


def phone_fragment(text):
    """Digits of a phone-like query without trunk/country prefix, so '024 551 7788',
    '0245517788' and '+233245517788' all match the stored E.164 number.
    Returns '' when the query doesn't look like a phone (< 6 digits)."""
    digits = "".join(ch for ch in (text or "") if ch.isdigit())
    if digits.startswith("233"):
        digits = digits[3:]
    digits = digits.lstrip("0")
    return digits if len(digits) >= 6 else ""


def local_phone(e164):
    """'+233245517788' -> '024 551 7788' (Ghana display format; others unchanged)."""
    digits = "".join(ch for ch in (e164 or "") if ch.isdigit())
    if digits.startswith("233") and len(digits) == 12:
        d = "0" + digits[3:]
        return f"{d[:3]} {d[3:6]} {d[6:]}"
    return e164 or ""


def money_short(value):
    """Decimal -> '8,580' or '8,580.50' (no currency symbol)."""
    v = Decimal(value or 0)
    if v == v.to_integral_value():
        return f"{v:,.0f}"
    return f"{v:,.2f}"


# Ghana mobile-money networks by prefix (after the trunk 0).
_MOMO = {
    "mtn": ("MTN MoMo", "MTN", ("24", "25", "53", "54", "55", "59")),
    "telecel": ("Telecel Cash", "VOD", ("20", "50")),
    "airteltigo": ("AirtelTigo Money", "ATL", ("26", "27", "56", "57")),
}


def momo_provider(number):
    """-> (key, label, paystack_bank_code) or (None, None, None)."""
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    if digits.startswith("233"):
        digits = digits[3:]
    digits = digits.lstrip("0")
    for key, (label, code, prefixes) in _MOMO.items():
        if digits[:2] in prefixes:
            return key, label, code
    return None, None, None


def mask_phone(number):
    """'+233245551412' -> '024 •• •• 412'."""
    local = local_phone(number).replace(" ", "")
    if len(local) < 7:
        return local or None
    return f"{local[:3]} •• •• {local[-3:]}"
