"""
Customer details in Ops on a need-to-know basis. Staff who can EDIT customers or
shipments (they contact or deliver to people) see full phone numbers, emails and street
addresses; everyone else (e.g. Finance, read-only roles) sees them masked - town and
region stay visible. Applied by field name, through nested data too.
"""
import re

PHONE_KEYS = {"phone", "contact_phone", "customer_phone", "payer_phone", "momo_payout_number", "number",
              "recipient_phone"}
EMAIL_KEYS = {"email"}
STREET_KEYS = {"line1", "line2", "landmark", "street", "address_line"}


def can_see(user):
    from apps.accounts.permissions import has_area_permission
    return bool(user and getattr(user, "is_authenticated", False)
                and (has_area_permission(user, "orders_customers", "edit")
                     or has_area_permission(user, "shipments", "edit")))


def _mask(key, v):
    if not isinstance(v, str) or not v:
        return v
    if key in EMAIL_KEYS and "@" in v:
        name, _, domain = v.partition("@")
        return f"{name[:1]}•••@{domain}"
    if key in PHONE_KEYS and len(re.sub(r"\D", "", v)) >= 7:
        from apps.common.text import mask_phone
        return mask_phone(v)
    if key in STREET_KEYS:
        return "Hidden"
    return v


def mask(data):
    if isinstance(data, dict):
        return {k: (_mask(k, v) if isinstance(v, str) else mask(v)) for k, v in data.items()}
    if isinstance(data, list):
        return [mask(x) for x in data]
    return data


class PiiMaskMixin:
    """For staff serializers: mask unless the viewer needs the details."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request") if hasattr(self, "context") else None
        return data if can_see(getattr(request, "user", None)) else mask(data)


# Phone numbers and emails inside free text (search subtitles, chat messages): customers
# often type their number into a message.
_PHONE_RX = re.compile(r"(?<![\w])(?:\+?233|0)\s?\d{2}\s?\d{3}\s?\d{4}(?![\w])")
_EMAIL_RX = re.compile(r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
TEXT_KEYS = {"subtitle", "body", "preview", "last_message", "snippet", "text", "title", "description"}


def mask_text(s):
    if not isinstance(s, str) or not s:
        return s
    from apps.common.text import mask_phone
    s = _PHONE_RX.sub(lambda m: mask_phone(re.sub(r"\s", "", m.group(0))), s)
    return _EMAIL_RX.sub(lambda m: f"{m.group(1)}•••@{m.group(2)}", s)


def mask_deep(data):
    """mask() by field name, plus phone numbers / emails inside free-text fields."""
    if isinstance(data, dict):
        out = {}
        for k, v in data.items():
            if isinstance(v, str):
                v = _mask(k, v)
                out[k] = mask_text(v) if k in TEXT_KEYS else v
            else:
                out[k] = mask_deep(v)
        return out
    if isinstance(data, list):
        return [mask_deep(x) for x in data]
    return data


def for_viewer(user, data):
    """What this staff member may see."""
    return data if can_see(user) else mask_deep(data)

