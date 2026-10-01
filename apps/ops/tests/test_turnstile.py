"""Cloudflare Turnstile on code-sending endpoints."""
import pytest
from django.test import override_settings

from apps.accounts import turnstile
from apps.accounts.models import OtpSendLog

pytestmark = pytest.mark.django_db
A = "/api/v1/auth/customer"
KEYS = {"TURNSTILE_SECRET_KEY": "test-secret", "TURNSTILE_SITE_KEY": "test-site"}


@pytest.fixture
def sms(monkeypatch):
    sent = []
    monkeypatch.setattr("apps.accounts.notifications.send_sms", lambda to, msg: sent.append(msg))
    return sent


def _busy(phone, n=2):
    for _ in range(n):
        OtpSendLog.objects.create(phone=phone, purpose="login")


@override_settings(**KEYS)
def test_challenge_after_threshold_then_token_passes(api, monkeypatch, customer_factory, sms):
    customer_factory("0245630001")
    phone = "+233245630001"
    _busy(phone)                                   # 2 codes this hour -> challenge
    r = api.post(f"{A}/otp/request/", {"phone": "0245630001"}, format="json")
    assert r.status_code == 428 and r.data["code"] == "challenge_required"
    assert r.data["site_key"] == "test-site" and r.data["reason"] == "number"
    assert sms == []                               # nothing sent
    calls = []
    monkeypatch.setattr(turnstile, "verify", lambda token, ip=None: calls.append(token) or (True, []))
    ok = api.post(f"{A}/otp/request/", {"phone": "0245630001", "challenge_token": "tok"},
                  format="json")
    assert ok.status_code == 200 and len(sms) == 1 and calls == ["tok"]


@override_settings(**KEYS)
def test_bad_token_is_refused(api, monkeypatch, customer_factory, sms):
    customer_factory("0245630002")
    _busy("+233245630002")
    monkeypatch.setattr(turnstile, "verify",
                        lambda token, ip=None: (False, ["invalid-input-response"]))
    r = api.post(f"{A}/otp/request/", {"phone": "0245630002", "challenge_token": "bad"},
                 format="json")
    assert r.status_code == 428 and r.data["code"] == "challenge_failed"
    assert r.data["errors"] == ["invalid-input-response"] and sms == []


@override_settings(**KEYS)
def test_signup_verifies_the_token_once(api, monkeypatch, sms):
    from apps.platform.services import set_settings
    set_settings("notifications", {"otp_challenge_mode": "always"}, actor=None)
    calls = []
    monkeypatch.setattr(turnstile, "verify", lambda token, ip=None: calls.append(token) or (True, []))
    r = api.post(f"{A}/signup/", {"full_name": "Ama", "phone": "0245630003",
                                  "accepted_terms": True, "challenge_token": "tok"}, format="json")
    assert r.status_code == 201 and calls == ["tok"]   # checked before create and before send: once


def test_off_without_secret(api, customer_factory, sms):
    customer_factory("0245630004")
    _busy("+233245630004", n=4)
    r = api.post(f"{A}/otp/request/", {"phone": "0245630004"}, format="json")
    assert r.status_code == 200 and len(sms) == 1
    assert api.get("/api/v1/shop/config/").data["features"]["challenge"] is False


@override_settings(**KEYS, TURNSTILE_HOSTNAMES=["ekatostore.co"])
def test_siteverify_hostname_and_fail_open(monkeypatch):
    class R:
        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b
    monkeypatch.setattr("apps.accounts.turnstile.httpx.post",
                        lambda *a, **k: R({"success": True, "hostname": "evil.test"}))
    assert turnstile.verify("t") == (False, ["hostname-mismatch"])
    monkeypatch.setattr("apps.accounts.turnstile.httpx.post",
                        lambda *a, **k: R({"success": True, "hostname": "ekatostore.co"}))
    assert turnstile.verify("t") == (True, [])

    def boom(*a, **k):
        raise OSError("down")
    monkeypatch.setattr("apps.accounts.turnstile.httpx.post", boom)
    assert turnstile.verify("t")[0] is True        # fail open; hard caps still apply
