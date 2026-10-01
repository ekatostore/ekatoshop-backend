import json

import pytest

from apps.orders.enums import PaymentStatus
from apps.orders.models import Order, Payment

pytestmark = pytest.mark.django_db

SHOP = "/api/v1/shop/orders/"
ADMIN = "/api/v1/orders/"
WEBHOOK = "/api/v1/webhooks/paystack/"


def _checkout(api, customer, campaign, tier, qty=1):
    api.force_authenticate(user=customer)
    r = api.post(SHOP, {"campaign_id": str(campaign.id), "tier_id": str(tier.id),
                        "quantity": qty, "region": "Greater Accra"}, format="json")
    api.force_authenticate(user=None)
    return r


def test_customer_checkout_returns_paystack_init(api, customer, live_campaign, tier):
    r = _checkout(api, customer, live_campaign, tier, qty=2)
    assert r.status_code == 201
    assert r.data["payment"]["reference"] and r.data["payment"]["access_code"] == "acc_test"
    assert Order.objects.filter(customer=customer).count() == 1


def test_customer_sees_only_own_orders(api, customer, live_campaign, tier):
    _checkout(api, customer, live_campaign, tier)
    from apps.accounts.models import Customer
    other = Customer.objects.create_customer(phone="0205551120", full_name="Kofi")
    api.force_authenticate(user=other)
    assert api.get(SHOP).data["count"] == 0
    api.force_authenticate(user=customer)
    assert api.get(SHOP).data["count"] == 1


def _webhook_payload(reference, txid=99):
    from apps.orders.models import Payment
    pay = Payment.objects.filter(paystack_reference=reference).first()
    amount = int(pay.amount * 100) if pay else 850000      # what Paystack really sends
    return {"event": "charge.success",
            "data": {"id": txid, "reference": reference, "amount": amount, "currency": "GHS",
                     "fees": 13000, "authorization": {"authorization_code": "AUTH_x"}}}


def test_webhook_confirms_payment(api, monkeypatch, customer, live_campaign, tier):
    monkeypatch.setattr("apps.orders.paystack.verify_signature", lambda raw, sig: True)
    r = _checkout(api, customer, live_campaign, tier, qty=2)
    ref = r.data["payment"]["reference"]
    body = json.dumps(_webhook_payload(ref))
    resp = api.post(WEBHOOK, data=body, content_type="application/json",
                    HTTP_X_PAYSTACK_SIGNATURE="sig")
    assert resp.status_code == 200
    p = Payment.objects.get(paystack_reference=ref)
    assert p.status == PaymentStatus.SUCCEEDED
    assert p.gateway_fee == 130  # 13000 pesewas / 100
    assert p.authorization_code == "AUTH_x"


def test_webhook_rejects_bad_signature(api, monkeypatch, customer, live_campaign, tier):
    monkeypatch.setattr("apps.orders.paystack.verify_signature", lambda raw, sig: False)
    r = _checkout(api, customer, live_campaign, tier)
    body = json.dumps(_webhook_payload(r.data["payment"]["reference"]))
    resp = api.post(WEBHOOK, data=body, content_type="application/json",
                    HTTP_X_PAYSTACK_SIGNATURE="bad")
    assert resp.status_code == 400
    assert Payment.objects.first().status == PaymentStatus.PENDING


def test_webhook_is_deduped(api, monkeypatch, customer, live_campaign, tier):
    monkeypatch.setattr("apps.orders.paystack.verify_signature", lambda raw, sig: True)
    r = _checkout(api, customer, live_campaign, tier, qty=2)
    ref = r.data["payment"]["reference"]
    body = json.dumps(_webhook_payload(ref, txid=1234))
    for _ in range(3):   # same event id three times
        assert api.post(WEBHOOK, data=body, content_type="application/json",
                        HTTP_X_PAYSTACK_SIGNATURE="sig").status_code == 200
    live_campaign.refresh_from_db()
    assert live_campaign.committed_units == 2       # counted once despite 3 deliveries


def test_admin_view_and_hold_rbac(api, staff_factory, customer, live_campaign, tier):
    _checkout(api, customer, live_campaign, tier)
    order = Order.objects.first()
    # Ops can view + hold (orders_customers view+edit)
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    assert api.get(ADMIN).status_code == 200
    assert api.post(f"{ADMIN}{order.id}/hold/",
                    {"held": True, "reason": "address check"}, format="json").status_code == 200
    order.refresh_from_db()
    assert order.is_held is True
    # Warehouse cannot even view orders
    api.force_authenticate(user=staff_factory("wh@e.test", "Warehouse"))
    assert api.get(ADMIN).status_code == 403
    # Support can view but cannot hold (no edit)
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.get(ADMIN).status_code == 200
    assert api.post(f"{ADMIN}{order.id}/hold/",
                    {"held": False}, format="json").status_code == 403


def test_manual_payment_confirms(api, staff_factory, customer, live_campaign, tier):
    _checkout(api, customer, live_campaign, tier, qty=2)
    order = Order.objects.first()
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    r = api.post(f"{ADMIN}{order.id}/record-payment/")
    assert r.status_code == 201
    order.refresh_from_db()
    assert order.escrow_state == "held"
