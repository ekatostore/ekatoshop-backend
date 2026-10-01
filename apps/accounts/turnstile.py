"""
Cloudflare Turnstile for code-sending endpoints (SMS-pumping defence).

The backend decides when a challenge is needed. When it is and the request has
no valid `challenge_token`, the endpoint answers 428:

    {"code": "challenge_required" | "challenge_failed", "detail", "site_key",
     "reason", "errors"?}

The app renders the widget, then repeats the same request with
`challenge_token`. Tokens are verified server-side with siteverify (single use;
one verification per request). If Cloudflare can't be reached we let the
request through and log it: the hard per-number / per-IP / daily caps still apply.
"""
import logging
import uuid

import httpx
from django.conf import settings

logger = logging.getLogger("ekatostore.accounts")
SITEVERIFY = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


def _cfg():
    from apps.platform.services import get_settings
    n = get_settings("notifications")
    return {"mode": n.get("otp_challenge_mode", "threshold"),
            "per_number": int(n.get("otp_challenge_per_number_hour", 2)),
            "per_ip": int(n.get("otp_challenge_per_ip_hour", 5))}


def enabled():
    return bool(getattr(settings, "TURNSTILE_SECRET_KEY", "")) and _cfg()["mode"] != "off"


def site_key():
    return getattr(settings, "TURNSTILE_SITE_KEY", "") or None


def needs_challenge(phone, ip):
    """-> reason string, or None."""
    from datetime import timedelta

    from django.utils import timezone

    from .models import OtpSendLog
    cfg = _cfg()
    if cfg["mode"] == "always":
        return "always"
    since = timezone.now() - timedelta(hours=1)
    if OtpSendLog.objects.filter(phone=phone, created_at__gte=since).count() >= cfg["per_number"]:
        return "number"
    if ip and OtpSendLog.objects.filter(ip=ip, created_at__gte=since).count() >= cfg["per_ip"]:
        return "ip"
    return None


def verify(token, ip=None):
    """-> (ok, error_codes). Network trouble fails open (logged)."""
    data = {"secret": settings.TURNSTILE_SECRET_KEY, "response": token,
            "idempotency_key": str(uuid.uuid4())}
    if ip:
        data["remoteip"] = ip
    try:
        resp = httpx.post(SITEVERIFY, data=data, timeout=5)
        body = resp.json()
    except Exception:  # noqa: BLE001
        logger.warning("Turnstile siteverify unreachable; allowing request (caps still apply)")
        return True, ["siteverify-unreachable"]
    if not body.get("success"):
        return False, list(body.get("error-codes") or ["invalid-input-response"])
    allowed = [h.strip().lower() for h in getattr(settings, "TURNSTILE_HOSTNAMES", []) if h.strip()]
    host = (body.get("hostname") or "").lower()
    if allowed and host not in allowed:
        return False, ["hostname-mismatch"]
    return True, []


def require(phone, ip, request):
    """Raise SendRefused(428) unless no challenge is needed or a valid token came in."""
    if request is None or not enabled() or getattr(request, "_turnstile_ok", False):
        return
    reason = needs_challenge(phone, ip)
    if reason is None:
        return
    from .customer_security import SendRefused
    data = getattr(request, "data", None) or {}
    token = str(data.get("challenge_token") or "").strip() if hasattr(data, "get") else ""
    if not token:
        raise SendRefused("challenge_required", "Please confirm you're not a robot.", 428,
                          site_key=site_key(), reason=reason)
    ok, errors = verify(token, ip)
    if not ok:
        raise SendRefused("challenge_failed", "That check didn't work. Please try again.", 428,
                          site_key=site_key(), reason=reason, errors=errors)
    request._turnstile_ok = True          # one verification per request (tokens are single-use)
