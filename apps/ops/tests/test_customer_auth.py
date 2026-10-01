"""Customer sign-in, sign-up and reset (C1–C17)."""
import re

import pytest
from django.utils import timezone

from apps.accounts.models import Customer, CustomerSession, OtpSendLog

pytestmark = pytest.mark.django_db
A = "/api/v1/auth/customer"


@pytest.fixture
def sms(monkeypatch):
    box = {"sent": []}

    def _send(to, msg):
        box["sent"].append((to, msg))
        box["code"] = re.search(r"\b(\d{6})\b", msg).group(1)
    monkeypatch.setattr("apps.accounts.notifications.send_sms", _send)
    # Account emails are branded (apps.common.mailer.send_branded): send them for
    # real (locmem in tests) and keep the plain-text body to read links and codes.
    from apps.common import mailer
    real_send = mailer.send_branded

    def _branded(to, email, **kw):
        msg = real_send(to, email, **kw)
        box.update(email_to=to, email_body=msg.body)
        return msg
    monkeypatch.setattr("apps.common.mailer.send_branded", _branded)
    return box


def _signup(api, **kw):
    body = {"full_name": "Ama Kyei", "phone": "0245517788", "accepted_terms": True,
            "password": "Strong1pass", **kw}
    return api.post(f"{A}/signup/", body, format="json")


def test_signup_requires_terms_and_records_consent(api, sms):
    r = api.post(f"{A}/signup/", {"full_name": "A",
                 "phone": "0245517788"}, format="json")
    assert r.status_code == 400 and "accepted_terms" in r.data
    r = _signup(api, marketing_whatsapp_opt_in=True, password="weakpass")
    assert r.status_code == 400 and "password" in r.data           # no number / capital
    r = _signup(api, marketing_whatsapp_opt_in=True, email="ama@example.com")
    assert r.status_code == 201 and r.data["expires_in"] == 600
    c = Customer.objects.get(phone="+233245517788")
    assert c.terms_version and c.terms_accepted_at and c.marketing_whatsapp_opt_in
    assert c.email_verified is False and "verify-email?token=" in sms["email_body"]
    dup = _signup(api, phone="0205550000", email="AMA@example.com")
    assert dup.status_code == 409 and dup.data["code"] == "email_exists"


def test_password_lockout_does_not_block_codes(api, sms):
    _signup(api)
    api.post(f"{A}/verify-phone/", {"phone": "0245517788",
             "code": sms["code"]}, format="json")
    for left in (4, 3, 2, 1):
        r = api.post(f"{A}/login/", {"identifier": "0245517788", "password": "Wrong1pass"},
                     format="json")
        assert r.data["attempts_remaining"] == left
    r = api.post(f"{A}/login/", {"identifier": "0245517788", "password": "Wrong1pass"},
                 format="json")
    assert r.status_code == 429 and r.data["code"] == "account_locked"
    ok = api.post(f"{A}/login/", {"identifier": "0245517788", "password": "Strong1pass"},
                  format="json")
    assert ok.status_code == 429                                    # still locked
    OtpSendLog.objects.all().delete()
    api.post(f"{A}/otp/request/", {"phone": "0245517788"}, format="json")
    r = api.post(f"{A}/otp/verify/", {"phone": "0245517788", "code": sms["code"]},
                 format="json")
    # code sign-in works
    assert r.status_code == 200
    assert Customer.objects.get(phone="+233245517788").locked_until is None


def test_reset_verify_then_confirm_with_token(api, sms):
    _signup(api)
    api.post(f"{A}/verify-phone/", {"phone": "0245517788",
             "code": sms["code"]}, format="json")
    opts = api.post(f"{A}/password-reset/options/",
                    {"phone": "0245517788"}, format="json").data
    # no verified email
    assert opts["sms"] and opts["email"] is None
    api.post(f"{A}/password-reset/", {"phone": "0245517788"}, format="json")
    bad = api.post(f"{A}/password-reset/verify/", {"phone": "0245517788", "code": "000000"},
                   format="json")
    assert bad.data["code"] in ("invalid_code", "code_expired")
    tok = api.post(f"{A}/password-reset/verify/", {"phone": "0245517788", "code": sms["code"]},
                   format="json").data["reset_token"]
    r = api.post(f"{A}/password-reset/confirm/", {"reset_token": tok, "new_password": "Newer1pass"},
                 format="json")
    assert r.status_code == 200 and r.data["token"] and "revoked_sessions" in r.data
    again = api.post(f"{A}/password-reset/confirm/",
                     {"reset_token": tok, "new_password": "Other1pass"}, format="json")
    # single-use
    assert again.data["code"] == "reset_token_invalid"


def test_sms_guard_country_and_caps(api, sms):
    r = api.post(f"{A}/start/", {"phone": "+447911123456"}, format="json")
    assert r.status_code == 400 and r.data["code"] == "unsupported_country"
    _signup(api)
    for _ in range(4):
        OtpSendLog.objects.create(phone="+233245517788", purpose="login")
    r = api.post(f"{A}/verify-phone/resend/",
                 {"phone": "0245517788"}, format="json")
    assert r.status_code == 429 and r.data["code"] in (
        "otp_limit", "otp_cooldown")


def test_email_code_only_for_verified_email(api, sms):
    _signup(api, email="kofi@example.com")
    c = Customer.objects.get(phone="+233245517788")
    c.phone_verified = True
    c.save()
    api.post(f"{A}/otp/request/", {"email": "kofi@example.com"}, format="json")
    assert "email_body" not in sms or "code is" not in sms.get(
        "email_body", "")
    token = re.search(r"token=(\S+)", sms["email_body"]).group(1)
    assert api.post(f"{A}/email/verify/", {"token": token},
                    format="json").status_code == 200
    OtpSendLog.objects.all().delete()
    api.post(f"{A}/otp/request/", {"email": "kofi@example.com"}, format="json")
    code = re.search(r"\b(\d{6})\b", sms["email_body"]).group(1)
    r = api.post(f"{A}/otp/verify/", {"email": "kofi@example.com", "code": code, "remember": False},
                 format="json")
    assert r.status_code == 200
    s = CustomerSession.objects.filter(customer=c).latest("created_at")
    assert s.idle_ttl_seconds == 12 * 3600


def test_google_flow(api, sms, monkeypatch, settings):
    settings.GOOGLE_OAUTH_CLIENT_IDS = ["web-client"]
    monkeypatch.setattr("apps.accounts.customer_security.verify_google_id_token",
                        lambda raw: {"sub": "g-123", "email": "yaw@gmail.com", "name": "Yaw"})
    r = api.post(f"{A}/google/", {"id_token": "x"}, format="json")
    assert r.data["status"] == "needs_phone"
    ticket = r.data["google_ticket"]
    api.post(f"{A}/google/send-code/", {"google_ticket": ticket, "phone": "0245517799"},
             format="json")
    done = api.post(f"{A}/google/complete/", {"google_ticket": ticket, "phone": "0245517799",
                                              "code": sms["code"], "accepted_terms": True},
                    format="json")
    assert done.status_code == 200 and done.data["created"] is True
    c = Customer.objects.get(phone="+233245517799")
    assert c.google_sub == "g-123" and c.email_verified
    again = api.post(f"{A}/google/", {"id_token": "x"}, format="json")
    # linked now
    assert again.data.get("token")


def test_public_config_stats_and_summary(api, sms, campaign_factory, customer_factory):
    from apps.notifications.tests.conftest import paid_order
    cfg = api.get("/api/v1/shop/config/").data
    assert cfg["password_policy"]["require_capital"] is True and "support" in cfg
    assert "live_campaigns" in api.get("/api/v1/shop/stats/").data
    c = campaign_factory("CA01", moq=10)
    cust = customer_factory("0245517700")
    paid_order(cust, c)
    api.force_authenticate(user=cust)
    s = api.get("/api/v1/shop/me/summary/").data
    assert s["open_commitments"] == 1 and s["funds_held_ghs"] != "0.00"
    assert timezone.now()
