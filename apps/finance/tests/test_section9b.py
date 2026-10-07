"""Section 9 (6b): refund receipt PDF, daily reconciliation report, Paystack disputes
with proof of delivery, customer account activity, order risk hold."""
from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.finance import services


@pytest.mark.django_db
def test_refund_receipt_only_once_paid(api, held_order, owner):
    _c, order, cust = held_order
    refund = services.queue_refund(order, actor=owner, reason="test", to_wallet=True)   # completes at once
    api.force_authenticate(user=cust)
    r = api.get(f"/api/v1/shop/refunds/{refund.id}/receipt/pdf/")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


@pytest.mark.django_db
def test_daily_report_counts_todays_money(api, owner, held_order):
    api.force_authenticate(user=owner)
    r = api.get("/api/v1/finance/daily-report/", {"date": timezone.localdate().isoformat()})
    data = r.json()
    assert r.status_code == 200 and data["money_in"]["paystack"]["count"] >= 1
    assert set(data["needs_attention"]) >= {"refunds_failed", "approvals_pending", "disputes_open"}


@pytest.mark.django_db
def test_disputes_are_recorded_with_proof_of_delivery(api, owner, held_order, monkeypatch):
    seen = []
    monkeypatch.setattr("apps.notifications.staff_alerts.dispute_opened", lambda d: seen.append(d.paystack_id))
    _c, order, _cust = held_order
    pay = order.payments.get(status="succeeded")
    data = {"id": 991, "status": "awaiting-merchant-feedback", "category": "chargeback",
            "transaction": {"reference": pay.paystack_reference, "amount": 850000}}
    d = services.record_dispute("charge.dispute.create", data)
    assert d.order_id == order.id and seen == ["991"]
    api.force_authenticate(user=owner)
    rows = api.get("/api/v1/finance/disputes/").json()
    assert rows[0]["order"]["code"] == order.code and "handed_over_at" in rows[0]["order"]
    services.record_dispute("charge.dispute.resolve", {**data, "resolution": "merchant-accepted"})
    d.refresh_from_db()
    assert d.resolved_at and d.resolution == "merchant-accepted"


@pytest.mark.django_db
def test_customers_see_their_account_changes(api, monkeypatch):
    from apps.accounts import payout
    from apps.accounts.models import Customer
    monkeypatch.setattr("apps.accounts.payout._sms", lambda *a: None)
    c = Customer.objects.create_customer(phone="0245517709", full_name="Efua", momo_payout_number="+233245517709")
    payout.set_payout_number(c, "+233209998800", via="account")
    api.force_authenticate(user=c)
    assert any(r["what"] == "Payout number changed" for r in api.get("/api/v1/shop/account/activity/").json())


@pytest.mark.django_db
@override_settings(RISK_HOLD_FROM=1000)
def test_new_account_big_order_to_new_address_is_held(held_order):
    from apps.orders import risk
    _c, order, _cust = held_order                      # brand-new customer, GHS 8,500
    order.is_held = False
    order.save(update_fields=["is_held"])
    assert risk.check(order) is True
    order.refresh_from_db()
    assert order.is_held and order.hold_reason_code == "risk_check"


@pytest.mark.django_db
@override_settings(RISK_HOLD_FROM=1000)
def test_regular_customer_to_usual_address_is_not_held(held_order):
    from apps.accounts.models import Customer
    from apps.engagement.models import CustomerAddress
    from apps.orders import risk
    _c, order, cust = held_order
    Customer.objects.filter(id=cust.id).update(created_at=timezone.now() - timedelta(days=90))
    a = CustomerAddress.objects.create(customer=cust, line1="12 Oxford St", city="Accra", region="Greater Accra")
    CustomerAddress.objects.filter(id=a.id).update(created_at=timezone.now() - timedelta(days=30))
    order.ship_to_snapshot = {"line1": "12 Oxford St", "city": "Accra"}
    order.is_held = False
    order.save(update_fields=["ship_to_snapshot", "is_held"])
    order.refresh_from_db()
    assert risk.check(order) is False
