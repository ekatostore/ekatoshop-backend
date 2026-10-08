"""
Customer sign-in safety: password policy, per-account lockout, SMS-pumping
guard for every code we send, email masking, and Google ID-token checks.
"""
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

# ------------------------------------------------------------------ password policy
POLICY = {"min_length": 8, "require_number": True, "require_capital": True}


def password_errors(password, customer=None):
    """[] if OK, else human messages. 8+ characters, a number and a capital,
    plus Django's common-password and similarity checks."""
    from django.contrib.auth import password_validation as pv
    errs = []
    pw = password or ""
    if len(pw) < POLICY["min_length"]:
        errs.append(f"Use at least {POLICY['min_length']} characters.")
    if POLICY["require_number"] and not re.search(r"\d", pw):
        errs.append("Include at least one number.")
    if POLICY["require_capital"] and not re.search(r"[A-Z]", pw):
        errs.append("Include at least one capital letter.")
    validators = [pv.CommonPasswordValidator(),
                  pv.UserAttributeSimilarityValidator(user_attributes=("full_name", "email", "phone"))]
    try:
        pv.validate_password(pw, customer, password_validators=validators)
    except Exception as exc:  # noqa: BLE001 - Django ValidationError
        errs += list(getattr(exc, "messages", [str(exc)]))
    return errs


# ------------------------------------------------------------------ lockout
MAX_FAILURES = 5
LOCKOUT = timedelta(minutes=15)


def locked_for(customer):
    if customer.locked_until and customer.locked_until > timezone.now():
        return int((customer.locked_until - timezone.now()).total_seconds())
    return 0


def register_failure(customer):
    """Count a wrong password. -> attempts remaining (0 = now locked)."""
    customer.failed_login_count += 1
    if customer.failed_login_count >= MAX_FAILURES:
        customer.locked_until = timezone.now() + LOCKOUT
        customer.failed_login_count = 0
        customer.save(update_fields=["failed_login_count", "locked_until", "updated_at"])
        return 0
    customer.save(update_fields=["failed_login_count", "updated_at"])
    return MAX_FAILURES - customer.failed_login_count


def clear_failures(customer):
    if customer.failed_login_count or customer.locked_until:
        customer.failed_login_count = 0
        customer.locked_until = None
        customer.save(update_fields=["failed_login_count", "locked_until", "updated_at"])


# ------------------------------------------------------------------ code sending
class SendRefused(Exception):
    def __init__(self, code, detail, status, **extra):
        super().__init__(detail)
        self.code, self.detail, self.status, self.extra = code, detail, status, extra


def _otp_settings():
    from apps.platform.services import get_settings
    n = get_settings("notifications")
    return {"countries": [c.strip().upper() for c in str(n.get("otp_allowed_countries", "GH")).split(",")
                          if c.strip()],
            # Countries we can't text (yet): their codes go by EMAIL (e.g. US, CA).
            "email_countries": [c.strip().upper() for c in str(n.get("email_code_countries", "")).split(",")
                                if c.strip()],
            "per_hour": int(n.get("otp_per_number_hour", 5)),
            "per_day": int(n.get("otp_per_number_day", 10)),
            "per_ip_hour": int(n.get("otp_per_ip_hour", 20)),
            "daily_cap": int(n.get("otp_daily_cap", 2000))}


def region_of(phone):
    import phonenumbers
    try:
        return phonenumbers.region_code_for_number(phonenumbers.parse(phone, None))
    except Exception:  # noqa: BLE001
        return None


def guard(phone, ip, *, channel="sms", request=None):
    """Raise SendRefused if a code may not be sent now (C3). Email codes cost
    nothing but still count toward the per-number caps."""
    from .models import OtpSendLog
    cfg = _otp_settings()
    if channel == "sms" and region_of(phone) not in cfg["countries"]:
        raise SendRefused("unsupported_country", "We can't send codes to numbers in this country yet.", 400)
    now = timezone.now()
    per_number = OtpSendLog.objects.filter(phone=phone)
    hour = per_number.filter(created_at__gte=now - timedelta(hours=1))
    if hour.count() >= cfg["per_hour"]:
        oldest = hour.order_by("created_at").values_list("created_at", flat=True).first()
        raise SendRefused("otp_limit", "Too many codes for this number. Try again later.", 429,
                          retry_after=int((oldest + timedelta(hours=1) - now).total_seconds()) + 1)
    day = per_number.filter(created_at__gte=now - timedelta(days=1))
    if day.count() >= cfg["per_day"]:
        oldest = day.order_by("created_at").values_list("created_at", flat=True).first()
        raise SendRefused("otp_limit", "Too many codes for this number today.", 429,
                          retry_after=int((oldest + timedelta(days=1) - now).total_seconds()) + 1)
    if ip and OtpSendLog.objects.filter(ip=ip, created_at__gte=now - timedelta(hours=1)) \
            .count() >= cfg["per_ip_hour"]:
        raise SendRefused("otp_limit", "Too many codes requested. Try again later.", 429,
                          retry_after=3600)
    if channel == "sms":
        today = OtpSendLog.objects.filter(channel="sms",
                                          created_at__date=timezone.localdate()).count()
        if today >= cfg["daily_cap"]:
            _alert_ceiling(today, cfg["daily_cap"])
            raise SendRefused("otp_limit", "We can't send codes right now. Please try again "
                              "later or contact support.", 429, retry_after=3600)
    from . import turnstile
    turnstile.require(phone, ip, request)     # 428 challenge_required / challenge_failed


def _alert_ceiling(count, cap):
    try:
        from apps.notifications import staff_alerts
        staff_alerts.emit("sms_ceiling", title=f"Daily SMS code ceiling reached ({count}/{cap})",
                          body="Code SMSes are paused until tomorrow - possible SMS pumping. "
                               "Check notifications.otp_* settings.", tone="bad",
                          target_type="settings", target_ref="notifications",
                          dedupe_key=f"sms_ceiling:{timezone.localdate()}")
    except Exception:  # noqa: BLE001
        pass


def sms_text(code, *, reset=False):
    text = f"Your Ekatostore {'reset ' if reset else ''}code is {code}. It expires in 10 minutes."
    host = getattr(settings, "OTP_WEB_OTP_HOST", "")
    return f"{text}\n\n@{host} #{code}" if host else text


def email_route(phone):
    """Numbers from the "verify by email" countries get their codes by email."""
    return region_of(phone) in _otp_settings()["email_countries"]


def can_receive_codes(phone):
    cfg = _otp_settings()
    return region_of(phone) in cfg["countries"] or region_of(phone) in cfg["email_countries"]


def _customer_email(phone):
    from .models import Customer
    return (Customer.objects.filter(phone=phone).values_list("email", flat=True).first() or "").strip()


def code_destination(phone, email=None):
    """{"code_channel": "sms"|"email", "sent_to": masked} - for responses and screens."""
    from apps.common.text import mask_phone
    if email_route(phone):
        e = (email or _customer_email(phone)).strip()
        return {"code_channel": "email", "sent_to": mask_email(e) if e else None}
    return {"code_channel": "sms", "sent_to": mask_phone(phone)}


def send_code(phone, purpose, request, *, channel="sms", email=None):
    """Guard, issue and deliver a code for `phone` (the OTP subject is always the
    phone, whatever the channel). Numbers from the "verify by email" countries are sent
    by email (the given address, else the account's). Returns the cooldown seconds.
    Raises SendRefused."""
    from . import notifications, services
    from .clientinfo import client_ip
    from .enums import VerificationPurpose
    from .models import OtpSendLog
    if channel == "sms" and email_route(phone):
        email = (email or _customer_email(phone)).strip()
        if not email:
            raise SendRefused("email_required", "We send codes for numbers in this country by email. "
                              "Add your email address to continue.", 400)
        channel = "email"
    ip = client_ip(request)
    guard(phone, ip, channel=channel, request=request)
    code = services.issue_otp(phone, purpose)
    reset = purpose == VerificationPurpose.RESET
    if channel == "email":
        from apps.common import emails
        from apps.common.mailer import send_branded
        send_branded(email, emails.sign_in_code(code, reset=reset),
                     tags={"type": "reset_code" if reset else "sign_in_code"})
    else:
        try:
            notifications.send_sms(phone, sms_text(code, reset=reset))
        except notifications.SmsUnavailable as exc:
            raise SendRefused("sms_unavailable", "We couldn't text your code right now. Try again in a "
                              "minute, or use another way to sign in.", 503) from exc
    OtpSendLog.objects.create(phone=phone, ip=ip, channel=channel, purpose=str(purpose))
    return int(services.OTP_RESEND_COOLDOWN.total_seconds())


EXPIRES_IN = 600


# ------------------------------------------------------------------ email
def mask_email(email):
    if not email or "@" not in email:
        return None
    local, domain = email.split("@", 1)
    return f"{local[:1]}•••@{domain}"


EMAIL_VERIFY_SALT = "customer-email-verify"


def send_email_verification(customer):
    from . import notifications, services
    if not customer.email:
        return
    token = services.make_signed_token({"cid": str(customer.id), "email": customer.email.lower()},
                                       salt=EMAIL_VERIFY_SALT)
    link = f"{settings.PUBLIC_SHOP_URL}/verify-email?token={token}"
    from apps.common import emails
    from apps.common.mailer import send_branded
    send_branded(customer.email, emails.confirm_email(customer.full_name, link), tags={"type": "confirm_email"})


# ------------------------------------------------------------------ reset token
RESET_SALT = "customer-reset-token"


def issue_reset_token(customer):
    customer.reset_nonce = secrets.token_hex(16)
    customer.save(update_fields=["reset_nonce", "updated_at"])
    from . import services
    return services.make_signed_token({"cid": str(customer.id), "n": customer.reset_nonce},
                                      salt=RESET_SALT)


# ------------------------------------------------------------------ Google
GOOGLE_SALT = "customer-google-ticket"


def verify_google_id_token(raw):
    """-> {sub, email, email_verified, name} or raise ValueError."""
    ids = list(getattr(settings, "GOOGLE_OAUTH_CLIENT_IDS", []) or [])
    if not ids:
        raise ValueError("Google sign-in isn't configured.")
    from google.auth.transport import requests as g_requests
    from google.oauth2 import id_token
    info = id_token.verify_oauth2_token(raw, g_requests.Request())   # signature, expiry, issuer
    if info.get("aud") not in ids:
        raise ValueError("Token wasn't issued for this app.")
    if info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise ValueError("Unexpected issuer.")
    if not info.get("email_verified"):
        raise ValueError("Google hasn't verified this email.")
    return {"sub": info["sub"], "email": (info.get("email") or "").lower(),
            "name": info.get("name") or ""}
