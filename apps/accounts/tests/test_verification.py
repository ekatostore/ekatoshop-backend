import pytest
from django.utils import timezone

from apps.accounts.enums import VerificationPurpose
from apps.accounts.models import VerificationCode
from apps.accounts.services import (
    OTP_MAX_ATTEMPTS,
    OTPResult,
    issue_otp,
    verify_otp,
)

pytestmark = pytest.mark.django_db

SUBJECT = "+233245517788"
PURPOSE = VerificationPurpose.LOGIN


def test_issue_and_verify_ok():
    raw = issue_otp(SUBJECT, PURPOSE)
    assert len(raw) == 6
    assert verify_otp(SUBJECT, PURPOSE, raw) == OTPResult.OK
    # consumed: a second verify finds no active challenge
    assert verify_otp(SUBJECT, PURPOSE, raw) == OTPResult.NOT_FOUND


def test_wrong_code_is_invalid_then_locks_out():
    issue_otp(SUBJECT, PURPOSE)
    for _ in range(OTP_MAX_ATTEMPTS - 1):
        assert verify_otp(SUBJECT, PURPOSE, "000000") == OTPResult.INVALID
    # final wrong attempt trips the lockout
    assert verify_otp(SUBJECT, PURPOSE, "000000") == OTPResult.LOCKED
    # even a correct code is refused while locked
    assert verify_otp(SUBJECT, PURPOSE, "123456") == OTPResult.LOCKED


def test_expired_code():
    raw = issue_otp(SUBJECT, PURPOSE)
    vc = VerificationCode.objects.filter(subject=SUBJECT).latest("created_at")
    vc.expires_at = timezone.now() - timezone.timedelta(seconds=1)
    vc.save(update_fields=["expires_at"])
    assert verify_otp(SUBJECT, PURPOSE, raw) == OTPResult.EXPIRED


def test_no_challenge():
    assert verify_otp("+233200000000", PURPOSE, "123456") == OTPResult.NOT_FOUND
