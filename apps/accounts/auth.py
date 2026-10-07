"""
Opaque token-session authentication for staff and customers.

A session issues a high-entropy token; only its SHA-256 hash is stored. The
client presents `Authorization: Bearer <token>`. Both slide on an inactivity
window that resets on every authenticated request: staff 8 hours, customers
30 days. Revocation (logout / "sign out other devices") flips `revoked_at`.
"""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import authentication, exceptions

from .models import CustomerSession, StaffSession

_SCHEME = "bearer"


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _client_meta(request):
    from .clientinfo import client_ip, client_user_agent
    return client_ip(request), client_user_agent(request)


def _is_passive(request):
    from .clientinfo import _is_trusted
    return (request.META.get("HTTP_X_PASSIVE_REQUEST") == "1"
            and _is_trusted(request.META.get("REMOTE_ADDR")))


def _geo_fields(ip):
    from .clientinfo import locate
    loc = locate(ip) or {}
    return {"location": (loc.get("label") or "")[:120], "country_code": loc.get("country_code") or ""}


def _staff_ttl():
    minutes = getattr(settings, "STAFF_SESSION_IDLE_MINUTES", None)
    if minutes:
        return timedelta(minutes=int(minutes))      # signed out after this long idle
    return timedelta(hours=getattr(settings, "STAFF_SESSION_IDLE_HOURS", 8))


def _customer_ttl():
    return timedelta(days=getattr(settings, "CUSTOMER_SESSION_DAYS", 30))


def create_staff_session(staff, request):
    raw = secrets.token_urlsafe(32)
    ip, ua = _client_meta(request)
    sess = StaffSession.objects.create(
        staff=staff, token_hash=_hash(raw), ip=ip, user_agent=ua, **_geo_fields(ip),
        expires_at=timezone.now() + _staff_ttl(),
    )
    return raw, sess.expires_at


SHORT_SESSION = timedelta(hours=12)      # "Keep me signed in" unticked


def create_customer_session(customer, request, remember=True):
    raw = secrets.token_urlsafe(32)
    ip, ua = _client_meta(request)
    ttl = _customer_ttl() if remember else SHORT_SESSION
    sess = CustomerSession.objects.create(
        customer=customer, token_hash=_hash(raw), ip=ip, user_agent=ua, **_geo_fields(ip),
        expires_at=timezone.now() + ttl,
        idle_ttl_seconds=None if remember else int(SHORT_SESSION.total_seconds()),
    )
    return raw, sess.expires_at


def revoke_others(model, principal_field, principal, keep_token_hash):
    return model.objects.filter(
        **{principal_field: principal}, revoked_at__isnull=True,
    ).exclude(token_hash=keep_token_hash).update(revoked_at=timezone.now())


class _BaseTokenAuthentication(authentication.BaseAuthentication):
    session_model = None
    principal_attr = None      # e.g. "staff" / "customer"
    sliding_ttl = None         # callable or None

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).decode()
        if not header:
            return None
        parts = header.split()
        if parts[0].lower() != _SCHEME or len(parts) != 2:
            return None
        raw = parts[1]
        try:
            session = self.session_model.objects.select_related(
                self.principal_attr
            ).get(token_hash=_hash(raw))
        except self.session_model.DoesNotExist as exc:
            raise exceptions.AuthenticationFailed(
                {"code": "invalid_token", "detail": "Invalid token."}) from exc

        if not session.is_active():
            raise exceptions.AuthenticationFailed(
                {"code": "session_expired", "detail": "Session expired or revoked."})

        principal = getattr(session, self.principal_attr)
        if not getattr(principal, "is_active", True) or getattr(
            principal, "is_suspended", False
        ):
            raise exceptions.AuthenticationFailed(
                {"code": "account_inactive", "detail": "Account is not active."})

        # Background polls (the bell) send X-Passive-Request: 1 through the BFF. They
        # must not count as activity, or an unattended console would never idle out.
        # Honoured only from a trusted proxy, like X-Forwarded-For.
        if not _is_passive(request):
            now = timezone.now()
            session.last_active_at = now
            if session.idle_ttl_seconds:
                session.expires_at = now + timedelta(seconds=session.idle_ttl_seconds)
                session.save(update_fields=["last_active_at", "expires_at", "updated_at"])
            elif self.sliding_ttl is not None:
                session.expires_at = now + self.sliding_ttl()
                session.save(update_fields=["last_active_at", "expires_at", "updated_at"])
            else:
                session.save(update_fields=["last_active_at", "updated_at"])

        request.auth_session = session
        return (principal, session)

    def authenticate_header(self, request):
        return "Bearer"


class StaffTokenAuthentication(_BaseTokenAuthentication):
    session_model = StaffSession
    principal_attr = "staff"
    sliding_ttl = staticmethod(_staff_ttl)


class CustomerTokenAuthentication(_BaseTokenAuthentication):
    session_model = CustomerSession
    principal_attr = "customer"
    sliding_ttl = staticmethod(_customer_ttl)
