"""Identity services: phone normalisation, referral codes, OTP lifecycle."""
import secrets
from datetime import timedelta

import phonenumbers
from django.contrib.auth.hashers import check_password, make_password
from django.core.exceptions import ValidationError
from django.utils import timezone

from . import enums
from .models import Customer, VerificationCode

DEFAULT_REGION = "GH"
OTP_LENGTH = 6
OTP_TTL = timedelta(minutes=10)
OTP_MAX_ATTEMPTS = 5
OTP_LOCKOUT = timedelta(minutes=15)
OTP_RESEND_COOLDOWN = timedelta(seconds=60)


def normalize_phone(raw, region=DEFAULT_REGION):
    """Return an E.164 phone string, or raise ValidationError."""
    try:
        parsed = phonenumbers.parse(raw, region)
    except phonenumbers.NumberParseException as exc:
        raise ValidationError(f"Invalid phone number: {raw}") from exc
    if not phonenumbers.is_valid_number(parsed):
        raise ValidationError(f"Invalid phone number: {raw}")
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)


def generate_referral_code():
    """Short, unique, unambiguous referral code."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
    while True:
        code = "".join(secrets.choice(alphabet) for _ in range(8))
        if not Customer.objects.filter(referral_code=code).exists():
            return code


# --- OTP ------------------------------------------------------------------
def issue_otp(subject, purpose):
    """Create a one-time code; returns the raw code (to be sent out-of-band)."""
    raw = "".join(secrets.choice("0123456789") for _ in range(OTP_LENGTH))
    VerificationCode.objects.create(
        subject=subject,
        purpose=purpose,
        code_hash=make_password(raw),
        expires_at=timezone.now() + OTP_TTL,
    )
    return raw


class OTPResult:
    OK = "ok"
    INVALID = "invalid"
    EXPIRED = "expired"
    LOCKED = "locked"
    NOT_FOUND = "not_found"


class OtpOutcome(str):
    """str-compatible verify result carrying structured metadata."""
    def __new__(cls, status, attempts_remaining=0, retry_after=0):
        obj = super().__new__(cls, status)
        obj.attempts_remaining = attempts_remaining
        obj.retry_after = retry_after
        return obj


def otp_cooldown_remaining(subject, purpose):
    """Seconds until another OTP may be sent (0 = may resend now)."""
    last = (VerificationCode.objects.filter(subject=subject, purpose=purpose)
            .order_by('-created_at').first())
    if not last:
        return 0
    elapsed = (timezone.now() - last.created_at).total_seconds()
    return max(0, int(OTP_RESEND_COOLDOWN.total_seconds() - elapsed))


def verify_otp(subject, purpose, raw):
    """Verify a code against the latest active challenge for (subject, purpose)."""
    now = timezone.now()
    vc = (
        VerificationCode.objects.filter(
            subject=subject, purpose=purpose, consumed_at__isnull=True,
        )
        .order_by("-created_at")
        .first()
    )
    if vc is None:
        return OtpOutcome(OTPResult.NOT_FOUND)
    if vc.locked_until and vc.locked_until > now:
        return OtpOutcome(OTPResult.LOCKED,
                          retry_after=int((vc.locked_until - now).total_seconds()))
    if vc.expires_at <= now:
        return OtpOutcome(OTPResult.EXPIRED)
    if check_password(raw, vc.code_hash):
        vc.consumed_at = now
        vc.save(update_fields=["consumed_at", "updated_at"])
        return OtpOutcome(OTPResult.OK)
    vc.attempts += 1
    if vc.attempts >= OTP_MAX_ATTEMPTS:
        vc.locked_until = now + OTP_LOCKOUT
    vc.save(update_fields=["attempts", "locked_until", "updated_at"])
    if vc.locked_until:
        return OtpOutcome(OTPResult.LOCKED,
                          retry_after=int(OTP_LOCKOUT.total_seconds()))
    return OtpOutcome(OTPResult.INVALID,
                      attempts_remaining=max(0, OTP_MAX_ATTEMPTS - vc.attempts))


__all__ = [
    "normalize_phone", "generate_referral_code",
    "issue_otp", "verify_otp", "OTPResult",
    "enums",
]


# --- Signed short-lived tokens (2FA pending, staff password reset) ---------
def make_signed_token(payload, salt):
    from django.core import signing
    return signing.dumps(payload, salt=salt)


def read_signed_token(token, salt, max_age):
    """Returns payload dict, or None if invalid/expired."""
    from django.core import signing
    try:
        return signing.loads(token, salt=salt, max_age=max_age)
    except signing.BadSignature:
        return None


# --- 2FA backup codes ------------------------------------------------------
def generate_backup_codes(staff, count):
    from .models import TwoFactorBackupCode
    staff.backup_codes.all().delete()  # regenerate replaces the set
    raw_codes = []
    for _ in range(count):
        code = f"{secrets.randbelow(10 ** 8):08d}"
        TwoFactorBackupCode.objects.create(staff=staff, code_hash=make_password(code))
        raw_codes.append(code)
    return raw_codes


def normalize_code(code) -> str:
    """Codes are SHOWN grouped ("3717-0672", "123 456"); compare the digits only."""
    return "".join(ch for ch in str(code or "") if not ch.isspace() and ch not in "-\u2013\u2014")   # hyphen, en dash, em dash


def consume_backup_code(staff, code) -> bool:
    from django.utils import timezone as _tz
    code = normalize_code(code)
    if not code:
        return False
    for bc in staff.backup_codes.filter(used_at__isnull=True):
        if check_password(code, bc.code_hash):
            bc.used_at = _tz.now()
            bc.save(update_fields=["used_at", "updated_at"])
            return True
    return False


def password_fingerprint(user):
    """A short fingerprint of the current password hash: put in reset links, so a link stops
    working the moment the password changes (one use), not just when it expires."""
    import hashlib
    return hashlib.sha256((user.password or "").encode()).hexdigest()[:16]

