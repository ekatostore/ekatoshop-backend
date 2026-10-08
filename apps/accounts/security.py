"""Staff account security helpers: TOTP (RFC 6238), device labels, login
history and the new-sign-in alert."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from datetime import timedelta

from django.utils import timezone

ISSUER = "ekatostore Ops"


# --------------------------------------------------------------------------- TOTP
def new_totp_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _hotp(secret, counter, digits=6):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    mac = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    o = mac[-1] & 0x0F
    code = (struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return f"{code:0{digits}d}"


def totp_now(secret, at=None):
    return _hotp(secret, int((at or time.time()) // 30))


def verify_totp(secret, code, window=1, at=None):
    """Accept the current 30-second step and ±`window` steps for clock drift."""
    if not secret or not code or not str(code).isdigit():
        return False
    step = int((at or time.time()) // 30)
    return any(hmac.compare_digest(_hotp(secret, step + d), str(code).strip())
               for d in range(-window, window + 1))


def otpauth_url(secret, email):
    from urllib.parse import quote
    return (f"otpauth://totp/{quote(ISSUER)}:{quote(email)}?secret={secret}"
            f"&issuer={quote(ISSUER)}&algorithm=SHA1&digits=6&period=30")


# --------------------------------------------------------------------------- devices
def device_label(ua):
    from .clientinfo import describe_device
    return describe_device(ua)["label"]


def location_for(ip):
    """IP -> 'Ghana · MTN' (country and network) from the local databases, or None."""
    from .clientinfo import locate
    loc = locate(ip)
    return loc["label"] if loc else None


# --------------------------------------------------------------------------- history
def _meta(request):
    from .auth import _client_meta
    return _client_meta(request)


def record_attempt(request, *, staff=None, email="", method, result):
    from .models import StaffLoginAttempt
    from .auth import _geo_fields
    ip, ua = _meta(request)
    att = StaffLoginAttempt.objects.create(
        staff=staff, email=(email or (staff.email if staff else ""))[:254], ip=ip,
        user_agent=ua or "", method=method, result=result, **_geo_fields(ip))
    if result == "success" and staff is not None:
        _maybe_alert_new_sign_in(staff, att)
    if str(result).startswith("failed"):
        _maybe_alert_failures()
    return att


def _maybe_alert_new_sign_in(staff, att):
    """Email on a sign-in from a device (user agent) or IP not seen before.
    Always emailed, whatever the person's notification preferences say."""
    from .models import StaffLoginAttempt
    seen = StaffLoginAttempt.objects.filter(staff=staff, result="success").exclude(id=att.id)
    if not seen.exists():
        return          # first ever sign-in (invite accept) - nothing to compare with
    same_device = seen.filter(user_agent=att.user_agent).exists()
    same_place = (seen.filter(country_code=att.country_code).exists() if att.country_code
                  else seen.filter(ip=att.ip).exists())
    if same_device and same_place:
        return
    from apps.finance.services import is_owner
    if not is_owner(staff):                      # Owners hear about everyone else's new devices
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.staff_new_device, staff, att)
    from apps.common import emails
    from apps.common.links import staff_link
    from apps.common.mailer import send_branded
    when = timezone.localtime(att.at).strftime("%d %b %Y, %H:%M")
    send_branded(staff.email, emails.staff_new_sign_in(
        device_label(att.user_agent), att.location or "Unknown location", att.ip or "Unknown", when,
        staff_link("/account")), tags={"type": "staff_new_sign_in"})
    from apps.notifications import staff_alerts
    staff_alerts.safe(staff_alerts.new_sign_in, staff, att)


def _maybe_alert_failures(window_minutes=15, limit=10):
    """Many failed staff sign-ins in a short window (password guessing) -> Owners, hourly at most."""
    from django.core.cache import cache

    from .models import StaffLoginAttempt
    n = StaffLoginAttempt.objects.filter(result__startswith="failed",
                                         at__gte=timezone.now() - timedelta(minutes=window_minutes)).count()
    if n >= limit and cache.add("staff_login_failures_alerted", 1, 3600):
        from apps.notifications import staff_alerts
        staff_alerts.safe(staff_alerts.staff_login_failures, n, window_minutes)
    return n

