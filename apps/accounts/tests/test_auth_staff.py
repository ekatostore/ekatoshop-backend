import re

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffInvitation, StaffUser

pytestmark = pytest.mark.django_db


@pytest.fixture
def api():
    return APIClient()


def make_staff(email="s@e.test", pw="Sup3r-secret-pw", role="Ops manager", **kw):
    return StaffUser.objects.create_user(
        email=email, full_name="S", password=pw, role=Role.objects.get(name=role), **kw)


def test_login_success_issues_token(api):
    make_staff()
    r = api.post("/api/v1/auth/staff/login/", {"email": "s@e.test",
                 "password": "Sup3r-secret-pw"}, format="json")
    assert r.status_code == 200 and r.data["token"]


def test_login_wrong_password(api):
    make_staff()
    r = api.post("/api/v1/auth/staff/login/", {"email": "s@e.test",
                 "password": "nope"}, format="json")
    assert r.status_code == 400
    assert StaffUser.objects.get(email="s@e.test").failed_login_count == 1


def test_authenticated_endpoint_requires_token(api):
    r = api.get("/api/v1/auth/staff/sessions/")
    assert r.status_code in (401, 403)


def test_token_grants_access_and_logout_revokes(api):
    make_staff()
    tok = api.post("/api/v1/auth/staff/login/", {"email": "s@e.test",
                   "password": "Sup3r-secret-pw"}, format="json").data["token"]
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
    assert api.get("/api/v1/auth/staff/sessions/").status_code == 200
    assert api.post("/api/v1/auth/staff/logout/").status_code == 204
    # token now revoked
    assert api.get("/api/v1/auth/staff/sessions/").status_code in (401, 403)


def test_2fa_flow(api, monkeypatch):
    staff = make_staff(email="fa@e.test")
    staff.two_factor_enabled = True
    staff.phone_2fa = "+233245517788"
    staff.save()
    captured = {}
    monkeypatch.setattr("apps.accounts.notifications.send_sms",
                        lambda to, msg: captured.update(code=re.search(r"\b(\d{6})\b", msg).group(1)))
    r = api.post("/api/v1/auth/staff/login/", {"email": "fa@e.test",
                 "password": "Sup3r-secret-pw"}, format="json")
    assert r.data["twofa_required"] is True
    pre = r.data["pre_auth_token"]
    r2 = api.post("/api/v1/auth/staff/login/2fa/",
                  {"pre_auth_token": pre, "code": captured["code"]}, format="json")
    assert r2.status_code == 200 and r2.data["token"]


def test_revoke_others_keeps_current(api):
    make_staff()
    # two sessions
    t1 = api.post("/api/v1/auth/staff/login/", {"email": "s@e.test",
                  "password": "Sup3r-secret-pw"}, format="json").data["token"]
    api.post("/api/v1/auth/staff/login/", {"email": "s@e.test",
             "password": "Sup3r-secret-pw"}, format="json")
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {t1}")
    assert len(api.get("/api/v1/auth/staff/sessions/").data) == 2
    resp = api.post("/api/v1/auth/staff/sessions/revoke-others/")
    assert resp.status_code == 200 and resp.data["revoked"] == 1
    data = api.get("/api/v1/auth/staff/sessions/").data
    assert len(data) == 1 and data[0]["current"] is True


def test_password_reset_flow(api):
    from django.core import mail
    make_staff(email="reset@e.test")
    api.post("/api/v1/auth/staff/password-reset/",
             {"email": "reset@e.test"}, format="json")
    assert len(mail.outbox) == 1
    token = re.search(r"token=([\w.:\-]+)", mail.outbox[0].body).group(1)
    r = api.post("/api/v1/auth/staff/password-reset/confirm/",
                 {"token": token, "new_password": "Brand-New-pw-99"}, format="json")
    assert r.status_code == 200
    # can log in with the new password
    r2 = api.post("/api/v1/auth/staff/login/", {"email": "reset@e.test",
                  "password": "Brand-New-pw-99"}, format="json")
    assert r2.status_code == 200


def test_invite_accept_creates_staff_with_role(api):
    role = Role.objects.get(name="Warehouse")
    inv = StaffInvitation.objects.create(
        email="new@e.test", role=role, token="invite-tok-123",
        expires_at=timezone.now() + timezone.timedelta(hours=72))
    r = api.post("/api/v1/auth/staff/invite/accept/",
                 {"token": "invite-tok-123", "full_name": "New Hire",
                  "password": "Warehouse-pw-123"}, format="json")
    assert r.status_code == 201 and r.data["token"]
    u = StaffUser.objects.get(email="new@e.test")
    assert u.role.name == "Warehouse"
    inv.refresh_from_db()
    assert inv.status == "accepted"


def test_invite_create_requires_settings_admin(api):
    make_staff(email="ops2@e.test", role="Ops manager")
    make_staff(email="owner2@e.test", role="Owner")
    role_id = str(Role.objects.get(name="Support").id)
    # Ops cannot invite
    tok = api.post("/api/v1/auth/staff/login/", {"email": "ops2@e.test",
                   "password": "Sup3r-secret-pw"}, format="json").data["token"]
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok}")
    assert api.post("/api/v1/auth/staff/invite/",
                    {"email": "x@e.test", "role_id": role_id}, format="json").status_code == 403
    # Owner can
    tok2 = api.post("/api/v1/auth/staff/login/", {"email": "owner2@e.test",
                    "password": "Sup3r-secret-pw"}, format="json").data["token"]
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {tok2}")
    assert api.post("/api/v1/auth/staff/invite/",
                    {"email": "x@e.test", "role_id": role_id}, format="json").status_code == 201
