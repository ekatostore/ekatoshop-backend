"""
Links to the frontend, built in one place so emails always match real pages.

FRONTEND_STAFF_URL is the site address ("https://ekatostore.com" or
"http://localhost:3000"). If someone sets it with "/ops" on the end, that's
handled too - staff pages always get exactly one "/ops".
"""
from django.conf import settings


def site_url() -> str:
    base = (getattr(settings, "FRONTEND_STAFF_URL", "") or "").rstrip("/")
    return base[:-4] if base.endswith("/ops") else base


def site_link(path: str) -> str:
    """A customer/public page, e.g. site_link("/secure/payout/abc")."""
    return f"{site_url()}{path}"


def staff_link(path: str) -> str:
    """A staff console page, e.g. staff_link("/reset?token=…") → …/ops/reset?token=…"""
    return f"{site_url()}/ops{path}"
