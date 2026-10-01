import re
"""Backend fixes for frontend integration: momo default, passwordless signup,
structured error codes, and the /me + resend endpoints."""
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Customer, Role, StaffUser

pytestmark = pytest.mark.django_db


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def sms(monkeypatch):
    box = {}
    monkeypatch.setattr("apps.accounts.notifications.send_sms",
                        lambda to, msg: box.update(to=to, code=re.search(r"\b(\d{6})\b", msg).group(1)))
    return box

SIGNUP = "/api/v1/auth/customer/signup/"
VERIFY = "/api/v1/auth/customer/verify-phone/"
RESEND = "/api/v1/auth/customer/verify-phone/resend/"
STAFF_LOGIN = "/api/v1/auth/staff/login/"
STAFF_ME = "/api/v1/auth/staff/me/"
CUSTOMER_ME = "/api/v1/auth/customer/me/"


# 1) MoMo number defaults to phone when not supplied
def test_signup_defaults_momo_to_phone(api, sms):
    api.post(SIGNUP, {"accepted_terms": True, "full_name": "Ama", "phone": "0245517788"}, format="json")
    c = Customer.objects.get(phone="+233245517788")
    assert c.momo_payout_number == "+233245517788"   # defaulted to the phone


def test_signup_keeps_explicit_momo(api, sms):
    api.post(SIGNUP, {"accepted_terms": True, "full_name": "Ama", "phone": "0245517788",
                      "momo_payout_number": "0209998877"}, format="json")
    c = Customer.objects.get(phone="+233245517788")
    assert c.momo_payout_number == "0209998877"


# 2) Passwordless account creation: signup (no password) -> verify -> OTP login
def test_passwordless_signup_and_otp_login(api, sms):
    r = api.post(SIGNUP, {"accepted_terms": True, "full_name": "Kofi", "phone": "0245517788"}, format="json")
    assert r.status_code == 201
    v = api.post(VERIFY, {"phone": "0245517788", "code": sms["code"]}, format="json")
    assert v.status_code == 200 and v.data["token"]
    # later, log in with a fresh OTP (no password ever set)
    api.post("/api/v1/auth/customer/otp/request/", {"phone": "0245517788"}, format="json")
    ov = api.post("/api/v1/auth/customer/otp/verify/",
                  {"phone": "0245517788", "code": sms["code"]}, format="json")
    assert ov.status_code == 200 and ov.data["token"]


# 3) Structured error codes
def test_staff_login_returns_codes_and_counters(api):
    StaffUser.objects.create_user(email="s@e.test", full_name="S",
                                  password="Right-pass-123",
                                  role=Role.objects.get(name="Finance"))
    r = api.post(STAFF_LOGIN, {"email": "s@e.test", "password": "wrong"}, format="json")
    assert r.status_code == 400
    assert r.data["code"] == "invalid_credentials"
    assert r.data["attempts_remaining"] == 4
    for _ in range(4):
        api.post(STAFF_LOGIN, {"email": "s@e.test", "password": "wrong"}, format="json")
    locked = api.post(STAFF_LOGIN, {"email": "s@e.test", "password": "Right-pass-123"},
                      format="json")
    assert locked.status_code == 429
    assert locked.data["code"] == "account_locked"
    assert locked.data["retry_after"] > 0 and "locked_until" in locked.data


def test_otp_verify_returns_code_and_attempts(api, sms):
    api.post(SIGNUP, {"accepted_terms": True, "full_name": "Kofi", "phone": "0245517788"}, format="json")
    r = api.post(VERIFY, {"phone": "0245517788", "code": "000000"}, format="json")
    assert r.status_code == 400
    assert r.data["code"] == "invalid_code"
    assert r.data["attempts_remaining"] == 4


def test_signup_and_resend_expose_timer(api, sms):
    r = api.post(SIGNUP, {"accepted_terms": True, "full_name": "Kofi", "phone": "0245517788"}, format="json")
    assert r.data["resend_available_in"] == 60
    again = api.post(RESEND, {"phone": "0245517788"}, format="json")
    assert again.status_code == 429
    assert again.data["code"] == "otp_cooldown" and again.data["resend_available_in"] > 0


# 4) /me endpoints
def test_staff_me_returns_role_and_permissions(api):
    staff = StaffUser.objects.create_user(email="fin@e.test", full_name="Fin",
                                          password="pw-xxxxxxxxxx",
                                          role=Role.objects.get(name="Finance"))
    api.force_authenticate(user=staff)
    r = api.get(STAFF_ME)
    assert r.status_code == 200
    assert r.data["role"] == "Finance"
    assert r.data["can_move_money"] is True
    perms = r.data["permissions"]
    assert perms["ledger_finance"]["create"] is True          # Finance can move money
    assert perms["campaigns"]["approve"] is False             # but not approve campaigns


def test_customer_me_returns_profile(api):
    c = Customer.objects.create_customer(phone="0245517788", full_name="Ama Kyei")
    api.force_authenticate(user=c)
    r = api.get(CUSTOMER_ME)
    assert r.status_code == 200
    assert r.data["full_name"] == "Ama Kyei"
    assert r.data["phone"] == "+233245517788"
    assert "wallet_balance" in r.data and "referral_code" in r.data
