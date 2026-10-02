"""Channels without a provider: never "sent", can't be switched on, and admins hear about it."""
import pytest
from django.test import override_settings

from apps.notifications import providers
from apps.notifications.engine import send_queued
from apps.notifications.enums import NotificationStatus
from apps.notifications.models import Notification, NotificationChannelConfig, StaffAlert

# As in production: no log-only stubs, and no provider keys.
PROD_LIKE = dict(NOTIFICATIONS_ALLOW_STUBS=False, RESEND_API_KEY="", SAILUP_API_KEY="")
URL = "/api/v1/notifications/channel-configs/"


@override_settings(**PROD_LIKE)
def test_every_unconnected_channel_refuses_to_pretend():
    for channel in ("whatsapp", "push", "email", "sms"):
        assert not providers.is_connected(channel)
        with pytest.raises(providers.NotConnected, match="not connected"):
            providers.send(channel, to="+233245690101", subject="", body="hi")


@pytest.mark.django_db
@override_settings(**PROD_LIKE)
def test_a_queued_message_on_an_unconnected_channel_fails_with_the_reason(owner, customer_factory):
    customer = customer_factory("0245690101")
    NotificationChannelConfig.objects.filter(channel="whatsapp").update(is_active=True)
    n = Notification.objects.create(recipient=customer, channel="whatsapp", subject="", body="Your order left Tema.",
                                    status=NotificationStatus.QUEUED, dedupe_key="nc-1")
    send_queued()
    n.refresh_from_db()
    assert n.status == NotificationStatus.FAILED
    assert n.error.startswith("not connected: WhatsApp")
    assert StaffAlert.objects.filter(kind="channel_not_connected", recipient=owner).exists()


@pytest.mark.django_db
@override_settings(**PROD_LIKE)
def test_an_unconnected_channel_cannot_be_switched_on(api, owner):
    api.force_authenticate(user=owner)
    cfg = NotificationChannelConfig.objects.get(channel="whatsapp")
    cfg.is_active = False
    cfg.save(update_fields=["is_active"])

    r = api.patch(f"{URL}{cfg.id}/", {"is_active": True}, format="json")
    assert r.status_code == 400 and "is_active" in r.json()

    listed = api.get(URL).json()
    rows = listed["results"] if isinstance(listed, dict) else listed
    assert next(x for x in rows if x["channel"] == "whatsapp")["connected"] is False

    # Other edits still work.
    assert api.patch(f"{URL}{cfg.id}/", {"cost": "0.0100"}, format="json").status_code == 200
