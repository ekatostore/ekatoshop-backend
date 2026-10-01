"""Email through Resend: API client, Django backend, notifications provider, webhook."""
import base64
import hashlib
import hmac
import json
import time

import pytest
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings

from apps.common import resend
from apps.common.email_backends import ResendEmailBackend
from apps.notifications import providers
from apps.notifications.engine import _to_address
from apps.notifications.enums import NotificationStatus
from apps.notifications.models import EmailSuppression, Notification

KEY = {"RESEND_API_KEY": "re_test_123", "DEFAULT_FROM_EMAIL": "Ekatostore <no-reply@notifications.ekatostore.co>"}
SECRET = "whsec_" + base64.b64encode(b"super-secret-signing-key").decode()


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {"id": "email_abc"}
        self.headers = headers or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class Calls(list):
    """The requests Resend received, plus `queue`: canned responses to return next."""

    queue: list


@pytest.fixture
def calls(monkeypatch):
    seen, queue = Calls(), []

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.append({"url": url, "json": json, "headers": headers})
        return queue.pop(0) if queue else FakeResponse()

    monkeypatch.setattr("apps.common.resend.requests.post", fake_post)
    monkeypatch.setattr("apps.common.resend.time.sleep", lambda s: None)
    seen.queue = queue
    return seen


@override_settings(**KEY)
def test_client_sends_payload_with_idempotency_and_attachments(calls):
    pid = resend.send_email(to="ama@example.com", subject="Receipt", text="Thanks", html="<p>Thanks</p>",
                            attachments=[("receipt.pdf", b"%PDF-1.4", "application/pdf")],
                            tags={"type": "receipt", "order": "KG 10472"}, idempotency_key="receipt-1")
    assert pid == "email_abc"
    c = calls[0]
    assert c["url"] == "https://api.resend.com/emails"
    assert c["headers"]["Authorization"] == "Bearer re_test_123"
    assert c["headers"]["Idempotency-Key"] == "receipt-1"
    assert c["json"]["to"] == ["ama@example.com"]
    assert c["json"]["attachments"][0] == {"filename": "receipt.pdf", "content": base64.b64encode(b"%PDF-1.4").decode(), "content_type": "application/pdf"}
    assert {"name": "order", "value": "KG_10472"} in c["json"]["tags"]


@override_settings(**KEY)
def test_client_retries_rate_limits_but_not_quota(calls):
    calls.queue += [FakeResponse(429, {"name": "rate_limit_exceeded", "message": "slow down"}, {"retry-after": "1"}), FakeResponse()]
    assert resend.send_email(to="a@example.com", subject="x", text="y") == "email_abc"
    assert len(calls) == 2
    calls.clear()
    calls.queue += [FakeResponse(429, {"name": "daily_quota_exceeded", "message": "quota"})]
    with pytest.raises(resend.ResendError) as err:
        resend.send_email(to="a@example.com", subject="x", text="y")
    assert err.value.code == "daily_quota_exceeded" and len(calls) == 1


@override_settings(**KEY)
def test_django_backend_sends_attachments_and_html(calls):
    msg = EmailMultiAlternatives("Your receipt", "Plain body", to=["ama@example.com"], reply_to=["help@ekatostore.co"])
    msg.attach_alternative("<p>HTML body</p>", "text/html")
    msg.attach("receipt.pdf", b"%PDF", "application/pdf")
    msg.idempotency_key = "receipt-KG10472"
    assert ResendEmailBackend().send_messages([msg]) == 1
    body = calls[0]["json"]
    assert body["text"] == "Plain body" and body["html"] == "<p>HTML body</p>"
    assert body["reply_to"] == ["help@ekatostore.co"]
    assert body["attachments"][0]["filename"] == "receipt.pdf"
    assert calls[0]["headers"]["Idempotency-Key"] == "receipt-KG10472"


@override_settings(**KEY)
def test_notification_email_goes_through_resend(calls):
    ok, pid = providers.send("email", to="ama@example.com", subject="Order shipped", body="It left Tema.\n\nTrack: https://ekatostore.co/orders/1", idempotency_key="notif-1")
    assert ok and pid == "email_abc"
    assert "https://ekatostore.co/orders/1</a>" in calls[0]["json"]["html"]
    assert calls[0]["json"]["text"].startswith("It left Tema.")


@override_settings(RESEND_API_KEY="")
def test_without_a_key_notifications_are_only_logged(calls):
    ok, pid = providers.send("email", to="ama@example.com", subject="x", body="y")
    assert ok and pid == "stub-email" and calls == []


def _signed(body: dict, *, secret=SECRET, msg_id="msg_1", ts=None):
    raw = json.dumps(body).encode()
    ts = ts or int(time.time())
    key = base64.b64decode(secret.split("_", 1)[1])
    sig = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + raw, hashlib.sha256).digest()).decode()
    return raw, {"HTTP_SVIX_ID": msg_id, "HTTP_SVIX_TIMESTAMP": str(ts), "HTTP_SVIX_SIGNATURE": f"v1,wrongsig v1,{sig}"}


URL = "/api/v1/notifications/webhooks/resend/"


@pytest.mark.django_db
@override_settings(RESEND_WEBHOOK_SECRET=SECRET)
def test_webhook_bounce_updates_notification_and_suppresses(client, customer_factory):
    cust = customer_factory("0245660001")
    cust.email = "gone@example.com"
    cust.save(update_fields=["email"])
    n = Notification.objects.create(recipient=cust, channel="email", subject="s", body="b",
                                    status=NotificationStatus.SENT, provider_message_id="email_42", dedupe_key="t-1")
    raw, headers = _signed({"type": "email.bounced", "created_at": "2026-09-30T10:00:00Z",
                            "data": {"email_id": "email_42", "to": ["gone@example.com"], "bounce": {"message": "Mailbox does not exist"}}})
    r = client.post(URL, data=raw, content_type="application/json", **headers)
    assert r.status_code == 200
    n.refresh_from_db()
    assert n.status == NotificationStatus.BOUNCED and "Mailbox does not exist" in n.error
    assert EmailSuppression.objects.filter(email="gone@example.com", reason="bounced").exists()
    assert _to_address(cust, "email") == ""
    # the same event again is ignored
    assert client.post(URL, data=raw, content_type="application/json", **headers).json()["duplicate"] is True


@pytest.mark.django_db
@override_settings(RESEND_WEBHOOK_SECRET=SECRET)
def test_webhook_rejects_bad_or_old_signatures(client):
    raw, headers = _signed({"type": "email.delivered", "data": {"email_id": "x"}}, secret="whsec_" + base64.b64encode(b"other").decode())
    assert client.post(URL, data=raw, content_type="application/json", **headers).status_code == 400
    raw, headers = _signed({"type": "email.delivered", "data": {"email_id": "x"}}, ts=int(time.time()) - 3600, msg_id="msg_old")
    assert client.post(URL, data=raw, content_type="application/json", **headers).status_code == 400


@pytest.mark.django_db
def test_webhook_needs_its_secret(client):
    raw, headers = _signed({"type": "email.delivered", "data": {}})
    assert client.post(URL, data=raw, content_type="application/json", **headers).status_code == 503


@override_settings(FRONTEND_STAFF_URL="http://localhost:3000")
def test_staff_links_point_at_real_pages():
    from apps.common.links import site_link, staff_link
    assert staff_link("/reset?token=t") == "http://localhost:3000/ops/reset?token=t"
    assert staff_link("/invite/abc") == "http://localhost:3000/ops/invite/abc"
    assert site_link("/secure/payout/x") == "http://localhost:3000/secure/payout/x"


@override_settings(FRONTEND_STAFF_URL="https://ekatostore.co/ops/")
def test_staff_links_never_double_the_ops_prefix():
    from apps.common.links import site_link, staff_link
    assert staff_link("/reset?token=t") == "https://ekatostore.co/ops/reset?token=t"
    assert site_link("/secure/payout/x") == "https://ekatostore.co/secure/payout/x"
