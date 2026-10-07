"""Staff controls: two-step verification required, sign-out after 30 min idle, and a
second approver (a different person) for money actions at or above the threshold."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.finance import approvals, services
from apps.finance.models import MoneyApproval
from apps.orders import services as order_services
from apps.orders.models import Payment
from apps.platform.models import Setting

FIN = "/api/v1/finance/"


def _threshold(v):
    Setting.objects.update_or_create(group="refund", defaults={"payload": {"second_approval_from": v}})


@pytest.mark.django_db
@override_settings(STAFF_2FA_REQUIRED=True)
def test_staff_must_set_up_two_step_verification(api, owner):
    api.force_authenticate(user=owner)
    r = api.get(f"{FIN}refunds/")
    assert r.status_code == 403 and "two_factor_required" in r.content.decode()
    me = api.get("/api/v1/auth/staff/me/")
    assert me.status_code == 200 and me.json()["two_factor_required"] is True     # setup stays reachable
    # their own account settings stay reachable (the Ops Account page loads them)
    assert api.get("/api/v1/ops/me/notifications/").status_code != 403
    owner.two_factor_enabled = True
    owner.save(update_fields=["two_factor_enabled"])
    assert api.get(f"{FIN}refunds/").status_code == 200


def test_staff_are_signed_out_after_30_idle_minutes():
    from apps.accounts.auth import _staff_ttl
    assert _staff_ttl() == timedelta(minutes=30)


@pytest.mark.django_db
def test_a_large_refund_needs_a_different_second_person(api, owner, staff_factory, held_order, monkeypatch):
    monkeypatch.setattr("apps.finance.paystack_transfers.create_refund", lambda **kw: {"id": 1})
    _threshold(1000)                                   # the order is GHS 8,500
    _c, order, _cust = held_order
    refund = services.queue_refund(order, actor=owner, reason="test")
    api.force_authenticate(user=owner)
    r = api.post(f"{FIN}refunds/{refund.id}/process/")
    assert r.status_code == 202 and r.json()["status"] == "awaiting_approval"
    refund.refresh_from_db()
    assert refund.status == "queued"                   # nothing sent yet
    approval_id = r.json()["approval_id"]
    assert api.post(f"{FIN}approvals/{approval_id}/approve/").status_code == 403   # not the same person

    finance = staff_factory("fin2@ekatostore.com", "Finance")
    api.force_authenticate(user=finance)
    assert api.post(f"{FIN}approvals/{approval_id}/approve/").status_code == 200
    refund.refresh_from_db()
    assert refund.status == "processing"
    a = MoneyApproval.objects.get(id=approval_id)
    assert a.requested_by_id == owner.id and a.decided_by_id == finance.id


@pytest.mark.django_db
def test_a_large_recorded_payment_needs_a_second_person(api, owner, staff_factory, held_order):
    _threshold(1000)
    c, _o, cust = held_order
    order, _pay = order_services.checkout(customer=cust, campaign_id=c.id, tier_id=c.tiers.first().id,
                                          quantity=1, create_payment=False, placed_via="staff")
    api.force_authenticate(user=owner)
    r = api.post(f"/api/v1/orders/{order.id}/record-payment/",
                 {"channel": "mobile_money", "payer_phone": "0209998877"}, format="json")
    assert r.status_code == 202
    assert not Payment.objects.filter(order=order, is_manual=True).exists()
    api.force_authenticate(user=staff_factory("fin3@ekatostore.com", "Finance"))
    assert api.post(f"{FIN}approvals/{r.json()['approval_id']}/approve/").status_code == 200
    p = Payment.objects.get(order=order, is_manual=True)
    assert p.payer_phone == "+233209998877" and p.collected_by_id == owner.id


@pytest.mark.django_db
def test_below_the_threshold_needs_no_second_person(owner):
    _threshold(10000)
    assert not approvals.needed(Decimal("9999.99"), owner)
    assert approvals.needed(Decimal("10000.00"), owner)
    assert not approvals.needed(Decimal("50000.00"), None)            # automatic paths aren't gated


@pytest.mark.django_db
def test_unmatched_manual_payments_are_flagged(owner, held_order, monkeypatch):
    alerts = []
    monkeypatch.setattr("apps.notifications.staff_alerts.manual_unmatched", lambda n, t: alerts.append(n))
    c, _o, cust = held_order
    order, _pay = order_services.checkout(customer=cust, campaign_id=c.id, tier_id=c.tiers.first().id,
                                          quantity=1, create_payment=False, placed_via="staff")
    p = order_services.record_manual_payment(order, owner, payer_phone="+233209998877")
    Payment.objects.filter(id=p.id).update(created_at=timezone.now() - timedelta(days=3))
    assert p.id in services.check_unmatched_manual_payments() and alerts == [1]
