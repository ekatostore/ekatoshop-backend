import re
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Customer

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


def test_signup_then_verify_logs_in(api, sms):
    r = api.post("/api/v1/auth/customer/signup/", {"accepted_terms": True, 
        "full_name": "Ama", "phone": "0245517788",
        "momo_payout_number": "0245517788", "password": "Customer-pw-123",
    }, format="json")
    assert r.status_code == 201
    c = Customer.objects.get(phone="+233245517788")
    assert c.phone_verified is False
    r2 = api.post("/api/v1/auth/customer/verify-phone/",
                  {"phone": "0245517788", "code": sms["code"]}, format="json")
    assert r2.status_code == 200 and r2.data["token"]
    c.refresh_from_db()
    assert c.phone_verified is True


def test_duplicate_signup_rejected(api, sms):
    c = Customer.objects.create_customer(phone="0245517788", full_name="X")
    c.phone_verified = True
    c.save(update_fields=["phone_verified"])
    r = api.post("/api/v1/auth/customer/signup/",
                 {"accepted_terms": True, "full_name": "Y", "phone": "0245517788"}, format="json")
    assert r.status_code == 409
    assert r.data["code"] == "phone_exists"


def test_signup_on_unverified_resends_not_dead_end(api, sms):
    Customer.objects.create_customer(phone="0245517788", full_name="X")  # unverified
    r = api.post("/api/v1/auth/customer/signup/",
                 {"accepted_terms": True, "full_name": "Y", "phone": "0245517788"}, format="json")
    assert r.status_code == 200                      # resend, not 409
    assert "resend_available_in" in r.data and "customer_id" in r.data


def test_password_login(api):
    Customer.objects.create_customer(phone="0245517788", full_name="Ama",
                                     password="Customer-pw-123")
    r = api.post("/api/v1/auth/customer/login/",
                 {"identifier": "0245517788", "password": "Customer-pw-123"}, format="json")
    assert r.status_code == 200 and r.data["token"]
    r2 = api.post("/api/v1/auth/customer/login/",
                  {"identifier": "0245517788", "password": "wrong"}, format="json")
    assert r2.status_code == 400


def test_otp_login_flow(api, sms):
    Customer.objects.create_customer(phone="0245517788", full_name="Ama")
    api.post("/api/v1/auth/customer/otp/request/", {"phone": "0245517788"}, format="json")
    r = api.post("/api/v1/auth/customer/otp/verify/",
                 {"phone": "0245517788", "code": sms["code"]}, format="json")
    assert r.status_code == 200 and r.data["token"]


def test_otp_request_unknown_number_is_silent(api, sms):
    r = api.post("/api/v1/auth/customer/otp/request/", {"phone": "0200000000"}, format="json")
    assert r.status_code == 200        # no enumeration
    assert "code" not in sms           # nothing sent


def test_customer_session_and_logout(api):
    Customer.objects.create_customer(phone="0245517788", full_name="Ama",
                                     password="Customer-pw-123")
    tok = api.post("/api/v1/auth/customer/login/",
                   {"identifier": "0245517788", "password": "Customer-pw-123"},
                   format="json").data["token"]
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
    assert api.get("/api/v1/auth/customer/sessions/").status_code == 200
    assert api.post("/api/v1/auth/customer/logout/").status_code == 204
    assert api.get("/api/v1/auth/customer/sessions/").status_code in (401, 403)


def test_customer_token_cannot_access_staff_endpoint(api):
    Customer.objects.create_customer(phone="0245517788", full_name="Ama",
                                     password="Customer-pw-123")
    tok = api.post("/api/v1/auth/customer/login/",
                   {"identifier": "0245517788", "password": "Customer-pw-123"},
                   format="json").data["token"]
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
    # a customer bearer token must not authenticate against staff session store
    assert api.get("/api/v1/auth/staff/sessions/").status_code in (401, 403)


def test_password_reset_flow(api, sms):
    Customer.objects.create_customer(phone="0245517788", full_name="Ama",
                                     password="Old-pw-123456")
    api.post("/api/v1/auth/customer/password-reset/", {"phone": "0245517788"}, format="json")
    r = api.post("/api/v1/auth/customer/password-reset/confirm/",
                 {"phone": "0245517788", "code": sms["code"],
                  "new_password": "New-pw-1234567"}, format="json")
    assert r.status_code == 200
    r2 = api.post("/api/v1/auth/customer/login/",
                  {"identifier": "0245517788", "password": "New-pw-1234567"}, format="json")
    assert r2.status_code == 200
