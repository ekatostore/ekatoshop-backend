from decimal import Decimal

import pytest

from apps.common.models import OutboxEvent
from apps.common.outbox import emit
from apps.finance import services as fin
from apps.fulfillment import services as fsvc
from apps.notifications.engine import drain_outbox
from apps.notifications.models import Notification
from apps.notifications.tests.conftest import paid_order

pytestmark = pytest.mark.django_db


def test_refund_queue_notifies_customer_on_channels(campaign_factory, customer_factory):
    c = campaign_factory("N001", moq=10)          # stays live -> cancellable
    cust = customer_factory("0245517788")
    order = paid_order(cust, c)
    fin.cancel_order(order, cust)                 # emits refund.queued
    drain_outbox()
    notes = Notification.objects.filter(recipient=cust)
    assert notes.count() == 2                     # sms + push
    sms = notes.get(channel="sms")
    assert sms.status == "sent" and sms.cost > Decimal("0")


def test_i18n_uses_twi_body(campaign_factory, customer_factory):
    c = campaign_factory("N002", moq=10)
    cust = customer_factory("0205551120", lang="tw")
    order = paid_order(cust, c)
    from apps.platform.models import Setting   # refunds over the instant limit wait for staff
    Setting.objects.update_or_create(group="refund", defaults={"payload": {"instant_limit": 1000000}})
    refund = fin.cancel_order(order, cust)
    fin.process_refund(refund.id, cust and None or None)  # actor None ok
    refund.refresh_from_db()
    fin.complete_refund(refund.transfer.reference)         # emits refund.completed (has tw)
    drain_outbox()
    completed = Notification.objects.filter(recipient=cust, channel="sms").order_by(
        "-created_at").first()
    # refund.completed tw body starts with "Wo sika"
    assert "Wo sika" in completed.body


def test_moq_reached_fans_out_to_all_buyers(campaign_factory, customer_factory, owner):
    c = campaign_factory("N003", moq=2)
    a = customer_factory("0245510001")
    b = customer_factory("0245510002")
    paid_order(a, c)
    paid_order(b, c)                              # crosses MOQ -> target_met
    c.refresh_from_db()
    fsvc.release_and_issue_po(c.id, owner)        # emits campaign.moq_reached
    drain_outbox()
    # the issue step asks for the moq_reached_v2 template (seeded active)
    recipients = set(Notification.objects.filter(
        template__key="moq_reached_v2").values_list("recipient_id", flat=True))
    assert recipients == {a.id, b.id}


def test_moq_reached_suppressed_when_notify_buyers_false(campaign_factory, customer_factory,
                                                         owner):
    c = campaign_factory("N003B", moq=1)
    paid_order(customer_factory("0245510009"), c)
    c.refresh_from_db()
    fsvc.release_and_issue_po(c.id, owner, notify_buyers=False)
    assert not OutboxEvent.objects.filter(topic="campaign.moq_reached").exists()


def test_drain_is_idempotent(campaign_factory, customer_factory):
    c = campaign_factory("N004", moq=10)
    cust = customer_factory("0245517788")
    order = paid_order(cust, c)
    fin.cancel_order(order, cust)
    drain_outbox()
    first = Notification.objects.count()
    drain_outbox()                               # replay
    assert Notification.objects.count() == first
    assert not OutboxEvent.objects.filter(processed_at__isnull=True).exists()


def test_unknown_topic_is_skipped(db):
    emit("weird.topic", {"x": 1})
    drain_outbox()
    ev = OutboxEvent.objects.get(topic="weird.topic")
    assert ev.processed_at is not None           # marked processed
    assert Notification.objects.count() == 0
