"""Section 9 extras: customer details masked in Ops search and support chat for staff who
don't need them; refund tracker data; the 5-minute "Undo cancel" window."""
from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.accounts.models import Customer
from apps.finance import cancellations, services

SEARCH = "/api/v1/ops/search/"


@pytest.mark.django_db
def test_search_masks_phone_numbers_for_finance(api, owner, staff_factory):
    Customer.objects.create_customer(phone="0245517707", full_name="Abena Searchable")
    api.force_authenticate(user=staff_factory("fin6@ekatostore.com", "Finance"))
    text = api.get(SEARCH, {"q": "Abena"}).content.decode()
    assert "Abena" in text and "551 7707" not in text and "5517707" not in text
    api.force_authenticate(user=owner)
    full = api.get(SEARCH, {"q": "Abena"}).content.decode()
    assert "7707" in full


@pytest.mark.django_db
def test_support_messages_mask_typed_numbers_for_finance(api, owner, staff_factory):
    c = Customer.objects.create_customer(phone="0245517708", full_name="Yaa")
    api.force_authenticate(user=c)
    r = api.post("/api/v1/shop/support/", {"topic": "other", "body": "Please call me on 020 999 8877"}, format="json")
    thread_id = r.json().get("id") or r.json().get("thread", {}).get("id")
    api.force_authenticate(user=staff_factory("fin7@ekatostore.com", "Finance"))
    seen = api.get(f"/api/v1/engagement/support/{thread_id}/").content.decode()
    assert "999 8877" not in seen and "9998877" not in seen
    api.force_authenticate(user=owner)
    assert "999 8877" in api.get(f"/api/v1/engagement/support/{thread_id}/").content.decode()


@pytest.mark.django_db
def test_refund_tracker_data(held_order, owner, monkeypatch):
    from apps.orders.buyer import latest_refund
    monkeypatch.setattr("apps.finance.paystack_transfers.create_refund", lambda **kw: {"id": 1})
    _c, order, _cust = held_order
    refund = services.queue_refund(order, actor=owner, reason="test")
    services.process_refund(refund.id, owner)
    r = latest_refund(order)
    assert r["requested_at"] and r["sent_at"] and r["reference"] and r["held_for_review"] is False


@pytest.mark.django_db
@override_settings(CANCEL_UNDO_MINUTES=5)
def test_undo_cancel_within_five_minutes(api, held_order):
    _c, order, cust = held_order
    api.force_authenticate(user=cust)
    r = api.post(f"/api/v1/shop/orders/{order.id}/cancel/", {"reason": ""}, format="json")
    assert r.status_code == 202 and r.json()["undo_until"]
    order.refresh_from_db()
    assert order.status == "awaiting_moq" and order.cancel_requested_at          # nothing happened yet
    assert cancellations.finalize(order.id) is None                               # window still open
    assert api.post(f"/api/v1/shop/orders/{order.id}/cancel/undo/").status_code == 200
    order.refresh_from_db()
    assert order.cancel_requested_at is None and order.status == "awaiting_moq"


@pytest.mark.django_db
@override_settings(CANCEL_UNDO_MINUTES=5)
def test_cancellation_happens_after_the_window(held_order):
    _c, order, cust = held_order
    cancellations.request(order)
    type(order).objects.filter(id=order.id).update(cancel_requested_at=timezone.now() - timedelta(minutes=6))
    refund = cancellations.finalize(order.id)
    order.refresh_from_db()
    assert refund is not None and order.status == "cancelled"


@pytest.mark.django_db
@override_settings(CANCEL_UNDO_MINUTES=5)
def test_too_late_if_the_group_filled_meanwhile(held_order):
    from apps.notifications.models import FeedItem
    c, order, cust = held_order
    cancellations.request(order)
    type(order).objects.filter(id=order.id).update(cancel_requested_at=timezone.now() - timedelta(minutes=6))
    type(c).objects.filter(id=c.id).update(status="target_met")
    assert cancellations.finalize(order.id) is None
    assert FeedItem.objects.filter(customer=cust, kind="cancel_too_late").exists()
