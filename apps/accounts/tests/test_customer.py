import pytest
from django.core.exceptions import ValidationError

from apps.accounts.models import Customer
from apps.accounts.services import normalize_phone

pytestmark = pytest.mark.django_db


def test_create_customer_normalizes_phone_and_hashes_password():
    c = Customer.objects.create_customer(
        phone="024 551 7788", full_name="Ama", password="s3cret-pass",
    )
    assert c.phone == "+233245517788"          # E.164, GH region
    assert c.password and c.password != "s3cret-pass"
    assert c.check_password("s3cret-pass")
    assert not c.check_password("wrong")
    assert len(c.referral_code) == 8


def test_otp_only_customer_has_no_usable_password():
    c = Customer.objects.create_customer(phone="0205551120", full_name="No Pass")
    assert not c.has_usable_password()
    assert not c.check_password("anything")


def test_referral_codes_are_unique():
    a = Customer.objects.create_customer(phone="0245517788", full_name="A")
    b = Customer.objects.create_customer(phone="0205551120", full_name="B")
    assert a.referral_code != b.referral_code


def test_invalid_phone_rejected():
    with pytest.raises(ValidationError):
        normalize_phone("not-a-number")
