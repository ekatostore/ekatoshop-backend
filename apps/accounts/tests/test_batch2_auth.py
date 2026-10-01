"""Batch-2 auth additions: phone entry, invite preview, session delete,
revoke-others count, reset-confirm token, staff 2FA masked phone + resend."""
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import Customer, Role, StaffInvitation, StaffUser

pytestmark = pytest.mark.django_db
AUTH = "/api/v1/auth"


@pytest.fixture
def api():
    return APIClient()


def _staff(email="s@e.test", role="Owner", **kw):
    return StaffUser.objects.create_user(email=email, full_name="S",
                                         password="Sup3r-secret-pw",
                                         role=Role.objects.get(name=role), **kw)


# ---- phone entry (screen 40) ----
def test_start_unknown_phone_routes_to_signup(api):
    r = api.post(f"{AUTH}/customer/start/", {"phone": "0245510000"}, format="json")
    assert r.status_code == 200 and r.data["action"] == "signup"
    assert r.data["masked_phone"] is None


def test_start_unverified_routes_to_verify(api):
    Customer.objects.create_customer(phone="0245510001", full_name="X")  # unverified
    r = api.post(f"{AUTH}/customer/start/", {"phone": "0245510001"}, format="json")
    assert r.status_code == 200 and r.data["action"] == "verify"
    assert r.data["masked_phone"] and r.data["resend_available_in"] >= 0


def test_start_verified_routes_to_login(api):
    c = Customer.objects.create_customer(phone="0245510002", full_name="X")
    c.phone_verified = True
    c.save(update_fields=["phone_verified"])
    r = api.post(f"{AUTH}/customer/start/", {"phone": "0245510002"}, format="json")
    assert r.status_code == 200 and r.data["action"] == "login"


# ---- invite preview ----
def test_invite_preview(api):
    owner = _staff("owner@e.test", "Owner")
    inv = StaffInvitation.objects.create(
        email="new@e.test", role=Role.objects.get(name="Finance"), token="tok-123",
        invited_by=owner,
        expires_at=__import__("django.utils", fromlist=["timezone"]).timezone.now()
        + __import__("datetime").timedelta(hours=72))
    r = api.get(f"{AUTH}/staff/invite/{inv.token}/")
    assert r.status_code == 200
    assert r.data["email"] == "new@e.test"
    assert r.data["role"]["name"] == "Finance"
    assert r.data["invited_by"]["email"] == "owner@e.test"


def test_invite_preview_bad_token(api):
    r = api.get(f"{AUTH}/staff/invite/nope/")
    assert r.status_code == 404 and r.data["code"] == "not_found"


# ---- staff session delete + revoke-others count ----
def test_staff_delete_one_session(api):
    _staff()
    t1 = api.post(f"{AUTH}/staff/login/",
                  {"email": "s@e.test", "password": "Sup3r-secret-pw"},
                  format="json").data["token"]
    api.post(f"{AUTH}/staff/login/",
             {"email": "s@e.test", "password": "Sup3r-secret-pw"}, format="json")
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {t1}")
    sessions = api.get(f"{AUTH}/staff/sessions/").data
    other = next(s for s in sessions if not s["current"])
    assert api.delete(f"{AUTH}/staff/sessions/{other['id']}/").status_code == 204
    assert len(api.get(f"{AUTH}/staff/sessions/").data) == 1


def test_customer_revoke_others_returns_count(api):
    c = Customer.objects.create_customer(phone="0245510003", full_name="X",
                                         password="Customer-pw-123")
    c.phone_verified = True
    c.save(update_fields=["phone_verified"])
    t1 = api.post(f"{AUTH}/customer/login/",
                  {"identifier": "0245510003", "password": "Customer-pw-123"},
                  format="json").data["token"]
    api.post(f"{AUTH}/customer/login/",
             {"identifier": "0245510003", "password": "Customer-pw-123"}, format="json")
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {t1}")
    r = api.post(f"{AUTH}/customer/sessions/revoke-others/")
    assert r.status_code == 200 and r.data["revoked"] == 1


# ---- customer reset confirm returns token + sessions_revoked ----
def test_customer_reset_confirm_returns_token(api):
    from apps.accounts import services
    from apps.accounts.enums import VerificationPurpose
    c = Customer.objects.create_customer(phone="0245510004", full_name="X",
                                         password="Old-pw-12345")
    c.phone_verified = True
    c.save(update_fields=["phone_verified"])
    # an existing session that should be revoked on reset
    api.post(f"{AUTH}/customer/login/",
             {"identifier": "0245510004", "password": "Old-pw-12345"}, format="json")
    code = services.issue_otp(c.phone, VerificationPurpose.RESET)
    r = api.post(f"{AUTH}/customer/password-reset/confirm/",
                 {"phone": "0245510004", "code": code, "new_password": "New-pw-12345"},
                 format="json")
    assert r.status_code == 200
    assert r.data["token"] and r.data["sessions_revoked"] >= 1


# ---- staff 2FA: masked phone on login + resend ----
def test_staff_2fa_masked_phone_and_resend(api):
    _staff("tfa@e.test", "Owner", two_factor_enabled=True, phone_2fa="+233244000111")
    r = api.post(f"{AUTH}/staff/login/",
                 {"email": "tfa@e.test", "password": "Sup3r-secret-pw"}, format="json")
    assert r.data["twofa_required"] is True
    assert r.data["masked_phone"].endswith("111")
    assert r.data["resend_available_in"] > 0          # initial cooldown, not zero
    token = r.data["pre_auth_token"]
    rr = api.post(f"{AUTH}/staff/login/2fa/resend/", {"pre_auth_token": token}, format="json")
    assert rr.status_code == 200 and "resend_available_in" in rr.data
    assert rr.data["masked_phone"].endswith("111")


# ---- token expiry returned + customer session slides ----
def test_login_returns_token_expiry(api):
    _staff("exp@e.test", "Owner")
    r = api.post(f"{AUTH}/staff/login/",
                 {"email": "exp@e.test", "password": "Sup3r-secret-pw"}, format="json")
    assert r.status_code == 200 and r.data["expires_at"]  # no-2FA branch carries expiry

    c = Customer.objects.create_customer(phone="0245510009", full_name="X",
                                         password="Customer-pw-123")
    c.phone_verified = True
    c.save(update_fields=["phone_verified"])
    rc = api.post(f"{AUTH}/customer/login/",
                  {"identifier": "0245510009", "password": "Customer-pw-123"},
                  format="json")
    assert rc.status_code == 200 and rc.data["expires_at"]


def test_customer_session_slides_on_activity(api):
    from apps.accounts.models import CustomerSession
    c = Customer.objects.create_customer(phone="0245510010", full_name="X",
                                         password="Customer-pw-123")
    c.phone_verified = True
    c.save(update_fields=["phone_verified"])
    tok = api.post(f"{AUTH}/customer/login/",
                   {"identifier": "0245510010", "password": "Customer-pw-123"},
                   format="json").data["token"]
    before = CustomerSession.objects.get(customer=c).expires_at
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
    api.get(f"{AUTH}/customer/me/")                       # one authenticated request
    after = CustomerSession.objects.get(customer=c).expires_at
    assert after > before                                 # expiry moved forward = sliding
