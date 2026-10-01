"""SMS through Sailup: client, send_sms, customer codes, notification engine, webhook."""
import hashlib
import hmac
import json
import time

import pytest
import requests
from django.test import RequestFactory, override_settings

from apps.accounts import customer_security as cs
from apps.accounts import notifications
from apps.accounts.enums import VerificationPurpose
from apps.common import sailup
from apps.notifications import providers
from apps.notifications.enums import NotificationStatus
from apps.notifications.models import Notification, StaffAlert

KEY = {"SAILUP_API_KEY": "sailup_test123", "SAILUP_SENDER_ID": "Ekatostore"}
SECRET = "whsec_sailup_test_secret"
URL = "/api/v1/notifications/webhooks/sailup/"


class FakeResponse:
    def __init__(self, status=202, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {"id": "58cf292d-417e", "status": "queued", "delivery_status": "", "quantity": 1}
        self.headers = headers or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class Calls(list):
    """Requests Sailup received, plus `queue`: canned responses (or exceptions) to give next."""

    queue: list


@pytest.fixture
def calls(monkeypatch):
    seen, queue = Calls(), []

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.append({"url": url, "json": json, "headers": headers})
        nxt = queue.pop(0) if queue else FakeResponse()
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    monkeypatch.setattr("apps.common.sailup.requests.post", fake_post)
    monkeypatch.setattr("apps.common.sailup.time.sleep", lambda s: None)
    seen.queue = queue
    return seen


# ---- client -----------------------------------------------------------------
@override_settings(**KEY)
def test_client_sends_the_documented_payload(calls):
    res = sailup.send_sms(to="+233241234567", body="Your Ekatostore code is 482915.")
    assert res["id"] == "58cf292d-417e"
    c = calls[0]
    assert c["url"] == "https://api.sailup.io/v1/sms/"
    assert c["headers"]["Authorization"] == "Bearer sailup_test123"
    assert c["json"] == {"from": "Ekatostore", "to": ["+233241234567"], "body": "Your Ekatostore code is 482915."}


@override_settings(**KEY)
def test_client_retries_only_when_the_message_was_not_accepted(calls):
    calls.queue += [FakeResponse(503, {"detail": "busy"}), FakeResponse()]
    assert sailup.send_sms(to="+233241234567", body="x")["id"]
    assert len(calls) == 2
    calls.clear()
    calls.queue += [requests.exceptions.ReadTimeout("no answer")]      # may already be queued
    with pytest.raises(sailup.SailupError):
        sailup.send_sms(to="+233241234567", body="x")
    assert len(calls) == 1                                              # no second (duplicate) send
    calls.clear()
    calls.queue += [FakeResponse(500, {"detail": "oops"})]
    with pytest.raises(sailup.SailupError):
        sailup.send_sms(to="+233241234567", body="x")
    assert len(calls) == 1


# ---- send_sms ------------------------------------------------------------------
def test_without_a_key_sms_is_only_logged(calls):
    assert notifications.send_sms("+233241234567", "hello") == ""
    assert calls == []


@pytest.mark.django_db
@override_settings(**KEY)
def test_send_sms_returns_the_message_id_and_alerts_on_account_problems(calls, owner):
    assert notifications.send_sms("+233241234567", "hello") == "58cf292d-417e"
    calls.queue += [FakeResponse(202, {"id": "m2", "status": "pending_balance", "delivery_status": ""})]
    with pytest.raises(notifications.SmsUnavailable):
        notifications.send_sms("+233241234567", "hello")
    assert StaffAlert.objects.filter(kind="sms_provider", dedupe_key="sms_provider:balance", recipient=owner).exists()
    calls.queue += [FakeResponse(401, {"detail": "Invalid API key"})]
    with pytest.raises(notifications.SmsUnavailable):
        notifications.send_sms("+233241234567", "hello")
    assert StaffAlert.objects.filter(kind="sms_provider", dedupe_key="sms_provider:http_401").exists()


@pytest.mark.django_db
@override_settings(**KEY)
def test_a_failed_code_send_is_refused_clearly(calls):
    calls.queue += [FakeResponse(503), FakeResponse(503), FakeResponse(503)]
    request = RequestFactory().post("/", REMOTE_ADDR="102.176.4.18")
    with pytest.raises(cs.SendRefused) as exc:
        cs.send_code("+233241230001", VerificationPurpose.LOGIN, request)
    assert exc.value.code == "sms_unavailable" and exc.value.status == 503


# ---- notification engine ---------------------------------------------------------
@pytest.mark.django_db
@override_settings(**KEY)
def test_notification_sms_goes_through_sailup(calls):
    assert providers.send("sms", to="+233241234567", subject="", body="Your order left Tema.") == (True, "58cf292d-417e")
    calls.queue += [FakeResponse(400, {"detail": "bad number"})]
    assert providers.send("sms", to="+233241234567", subject="", body="x") == (False, "")


# ---- webhook -----------------------------------------------------------------
def _signed(body, *, secret=SECRET, delivery="d-1", ts=None):
    raw = json.dumps(body).encode()
    ts = str(ts or int(time.time()))
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {"HTTP_X_SAILUP_SIGNATURE": f"sha256={sig}", "HTTP_X_SAILUP_TIMESTAMP": ts,
                 "HTTP_X_SAILUP_DELIVERY_ID": delivery, "HTTP_X_SAILUP_EVENT": body.get("event", "")}


def _event(kind, message_id):
    return {"event": f"message.{kind}", "created_at": "2026-09-30T18:05:00Z",
            "data": {"message_id": message_id, "recipient": "+233241234567", "sender": "Ekatostore", "delivery_status": kind}}


@pytest.mark.django_db
@override_settings(SAILUP_WEBHOOK_SECRET=SECRET)
def test_webhook_updates_the_notification(client, customer_factory):
    cust = customer_factory("0245690001")
    n = Notification.objects.create(recipient=cust, channel="sms", subject="", body="b", status=NotificationStatus.SENT,
                                    provider_message_id="msg-1", dedupe_key="s-1")
    raw, headers = _signed(_event("delivered", "msg-1"))
    assert client.post(URL, data=raw, content_type="application/json", **headers).status_code == 200
    n.refresh_from_db()
    assert n.status == NotificationStatus.DELIVERED
    assert client.post(URL, data=raw, content_type="application/json", **headers).json()["duplicate"] is True

    m = Notification.objects.create(recipient=cust, channel="sms", subject="", body="b", status=NotificationStatus.SENT,
                                    provider_message_id="msg-2", dedupe_key="s-2")
    raw, headers = _signed(_event("rejected", "msg-2"), delivery="d-2")
    client.post(URL, data=raw, content_type="application/json", **headers)
    m.refresh_from_db()
    assert m.status == NotificationStatus.FAILED and m.error == "SMS rejected"


@pytest.mark.django_db
@override_settings(SAILUP_WEBHOOK_SECRET=SECRET)
def test_webhook_rejects_bad_signatures(client):
    raw, headers = _signed(_event("delivered", "x"), secret="someone-else")
    assert client.post(URL, data=raw, content_type="application/json", **headers).status_code == 400


@pytest.mark.django_db
def test_webhook_needs_its_secret(client):
    raw, headers = _signed(_event("delivered", "x"))
    assert client.post(URL, data=raw, content_type="application/json", **headers).status_code == 503
