"""Twilio: SMS outside Ghana. +233 -> Sailup, other countries -> Twilio; codes only to the
countries in Ops -> Notifications; signed delivery reports; account problems alert admins."""
import base64
import hashlib
import hmac

import pytest
from django.test import RequestFactory, override_settings

from apps.accounts import customer_security as cs
from apps.accounts import notifications
from apps.accounts.enums import VerificationPurpose
from apps.common import sms, twilio

TW = {"TWILIO_ACCOUNT_SID": "AC123", "TWILIO_AUTH_TOKEN": "tok", "TWILIO_MESSAGING_SERVICE_SID": "MG123",
      "TWILIO_STATUS_CALLBACK_URL": "https://api.ekatostore.com/api/v1/notifications/webhooks/twilio/"}


class Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.headers, self.text = status, body or {}, {}, ""

    def json(self):
        return self._body


class Calls(list):
    """Requests Twilio received; `queue` holds canned responses (default: accepted)."""

    def __init__(self):
        super().__init__()
        self.queue = []


@pytest.fixture
def posts(monkeypatch):
    sent = Calls()

    def post(url, data=None, auth=None, **kw):
        sent.append({"url": url, "data": data, "auth": auth})
        return sent.queue.pop(0) if sent.queue else Resp(201, {"sid": "SM1", "status": "queued"})
    monkeypatch.setattr("apps.common.twilio.requests.post", post)
    return sent


def test_ghana_goes_to_sailup_everything_else_to_twilio():
    assert sms.provider_for("+233241234567") == "sailup"
    assert sms.provider_for("+447400123423") == "twilio"
    assert sms.provider_for("+2348031234567") == "twilio"


@override_settings(**TW)
def test_twilio_sends_through_the_messaging_service(posts):
    assert notifications.send_sms("+447400123423", "Your code is 482915") == "SM1"
    d = posts[0]["data"]
    assert d["To"] == "+447400123423" and d["MessagingServiceSid"] == "MG123" and d["StatusCallback"].endswith("/twilio/")
    assert posts[0]["auth"] == ("AC123", "tok")


@pytest.mark.django_db
@override_settings(**TW)
def test_codes_only_to_allowed_countries(posts):
    # A real-format UK mobile (07700 900xxx is the TV/film range: not a valid number, so no country).
    from apps.platform.models import Setting
    req = RequestFactory().post("/", REMOTE_ADDR="102.176.4.19")
    with pytest.raises(cs.SendRefused) as exc:                     # default: Ghana only
        cs.send_code("+447400123424", VerificationPurpose.LOGIN, req)
    assert exc.value.code == "unsupported_country"
    Setting.objects.update_or_create(group="notifications", defaults={"payload": {"otp_allowed_countries": "GH,GB"}})
    cs.send_code("+447400123424", VerificationPurpose.LOGIN, req)
    assert posts and posts[-1]["data"]["To"] == "+447400123424"


@pytest.mark.django_db
@override_settings(**TW)
def test_account_problems_alert_admins(posts, owner):
    from apps.notifications.models import StaffAlert
    posts.queue.append(Resp(400, {"code": 21408, "message": "Permission to send an SMS has not been enabled for the region"}))
    with pytest.raises(notifications.SmsUnavailable):
        notifications.send_sms("+447400123425", "x")
    assert StaffAlert.objects.filter(kind="sms_provider", dedupe_key="sms_provider:twilio_http_400").exists()


def test_without_twilio_foreign_numbers_are_refused_not_faked(settings):
    settings.SAILUP_API_KEY = "k"                                  # Sailup on, Twilio not set
    for k in ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_MESSAGING_SERVICE_SID", "TWILIO_FROM_NUMBER"):
        setattr(settings, k, "")
    with pytest.raises(notifications.SmsUnavailable):
        notifications.send_sms("+447400123426", "x")


def _sign(url, params, token="tok"):
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()).decode()


@pytest.mark.django_db
@override_settings(**TW)
def test_signed_delivery_reports_update_the_notification(api):
    params = {"MessageSid": "SM9", "MessageStatus": "delivered", "To": "+447400123427"}
    url = TW["TWILIO_STATUS_CALLBACK_URL"]
    assert api.post("/api/v1/notifications/webhooks/twilio/", params, HTTP_X_TWILIO_SIGNATURE="bad").status_code == 400
    r = api.post("/api/v1/notifications/webhooks/twilio/", params, HTTP_X_TWILIO_SIGNATURE=_sign(url, params))
    assert r.status_code == 200
    assert twilio.valid_signature(url, params, _sign(url, params), "tok")


@pytest.mark.django_db
def test_shop_config_lists_the_code_countries_for_the_phone_picker(api):
    from django.core.cache import cache

    from apps.platform.models import Setting
    cache.clear()
    assert api.get("/api/v1/shop/config/").json()["sms_countries"] == ["GH"]
    Setting.objects.update_or_create(group="notifications", defaults={"payload": {"otp_allowed_countries": "gh, cn ,GB"}})
    cache.clear()
    assert api.get("/api/v1/shop/config/").json()["sms_countries"] == ["GH", "CN", "GB"]


@pytest.mark.django_db
def test_saving_settings_refreshes_the_shop_config_at_once(api, owner):
    from django.core.cache import cache
    cache.clear()
    assert api.get("/api/v1/shop/config/").json()["sms_countries"] == ["GH"]      # now cached
    api.force_authenticate(user=owner)
    r = api.put("/api/v1/platform/settings/notifications/", {"payload": {"otp_allowed_countries": "GH,CN"}}, format="json")
    assert r.status_code == 200
    api.force_authenticate(user=None)
    assert api.get("/api/v1/shop/config/").json()["sms_countries"] == ["GH", "CN"]


def test_local_ghana_numbers_go_to_sailup_in_international_format(monkeypatch, settings):
    """Some numbers are stored the local way ("054..."); they're Ghana, not "abroad"."""
    assert sms.provider_for("0548452849") == "sailup"
    assert sms.provider_for("054 845 2849") == "sailup"
    assert sms.normalize("054 845 2849") == "+233548452849"
    assert sms.provider_for("+447400123456") == "twilio"
    seen = {}
    settings.SAILUP_API_KEY = "k"
    monkeypatch.setattr("apps.common.sailup.send_sms", lambda to, body: seen.update(to=to) or {"id": "m1", "status": "sent"})
    assert sms.send("0548452849", "code 1")["provider"] == "sailup" and seen["to"] == "+233548452849"
