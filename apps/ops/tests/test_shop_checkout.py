"""Shop, campaign, checkout & payments (S1–S17)."""
from decimal import Decimal

import pytest

from apps.notifications.tests.conftest import paid_order
from apps.orders import payments as pay_flow
from apps.orders.models import Order, Payment, SavedCard

pytestmark = pytest.mark.django_db
SHOP = "/api/v1/shop"


@pytest.fixture(autouse=True)
def paystack(monkeypatch):
    calls = {}
    monkeypatch.setattr("apps.orders.paystack.initialize_transaction",
                        lambda **kw: {"authorization_url": "https://pay.test/x",
                                      "access_code": "AC_1"})

    def momo(**kw):
        calls["momo"] = kw
        return {"status": "pay_offline", "display_text": "Approve on your phone"}
    monkeypatch.setattr("apps.orders.paystack.charge_mobile_money", momo)
    monkeypatch.setattr("apps.orders.paystack.charge_bank_transfer",
                        lambda **kw: {"status": "pending_bank_transfer", "account_name": "Paystack",
                                      "account_number": "1234567890", "bank": {"name": "Test Bank"},
                                      "account_expires_at": "2026-09-28T12:30:00Z"})
    return calls


def _band_campaign(campaign_factory, code, moq=100):
    """The factory makes one tier; turn it into 0–49 and add a cheaper 50+ band.
    (Queryset update / bulk_create: tiers are locked once published.)"""
    from apps.campaigns.models import CampaignTier
    c = campaign_factory(code, moq=moq)
    t1 = c.tiers.order_by("sequence").first()
    CampaignTier.objects.filter(pk=t1.pk).update(min_quantity=None, max_quantity=49)
    CampaignTier.objects.bulk_create([CampaignTier(
        campaign=c, label="Tier 2", sequence=t1.sequence + 1,
        unit_price_ghs=t1.unit_price_ghs - Decimal("300"), min_quantity=50,
        max_quantity=None, is_active=True)])
    t1.refresh_from_db()
    t2 = c.tiers.get(sequence=t1.sequence + 1)
    return c, t1, t2


def test_quote_and_band_tier(api, campaign_factory, customer_factory):
    c, t1, t2 = _band_campaign(campaign_factory, "S101")
    q = api.post(f"{SHOP}/checkout/quote/", {"campaign_id": str(c.id), "quantity": 2,
                                             "region": "Greater Accra"}, format="json").data
    # medium x Accra outskirts (region only): 90 + 30 for the second unit
    assert q["tier"]["id"] == str(t1.id) and Decimal(q["delivery_fee"]) == Decimal("120.00")
    assert Decimal(q["total"]) == t1.unit_price_ghs * 2 + 120
    from apps.campaigns.models import Campaign
    Campaign.objects.filter(pk=c.pk).update(committed_units=t2.min_quantity)
    cust = customer_factory("0245590001")
    api.force_authenticate(user=cust)
    r = api.post(f"{SHOP}/orders/", {"campaign_id": str(c.id), "tier_id": str(t1.id),
                                     "quantity": 1, "region": "Ashanti"}, format="json")
    assert r.status_code == 409 and r.data["code"] == "tier_changed"
    assert r.data["current_tier"]["id"] == str(t2.id)
    ok = api.post(f"{SHOP}/orders/", {"campaign_id": str(c.id), "quantity": 1,
                                      "region": "Ashanti", "delivery_fee": "0"}, format="json")
    assert ok.status_code == 201
    o = Order.objects.get(id=ok.data["order"]["id"])
    assert o.chosen_tier_id == t2.id and o.delivery_fee == Decimal("180.00")   # browser fee ignored (rest of Ghana)
    assert o.price_held_until is not None
    bad = api.post(f"{SHOP}/orders/", {"campaign_id": str(c.id), "quantity": 1}, format="json")
    assert bad.data["code"] == "delivery_required"


def test_momo_prompt_poll_and_pay_again(api, monkeypatch, paystack, campaign_factory,
                                        customer_factory):
    c, t1, _ = _band_campaign(campaign_factory, "S102")
    cust = customer_factory("0245590002")
    api.force_authenticate(user=cust)
    r = api.post(f"{SHOP}/orders/", {"campaign_id": str(c.id), "quantity": 1,
                                     "region": "Greater Accra", "method": "momo"}, format="json")
    assert r.status_code == 201 and r.data["payment"]["charge_status"] == "pay_offline"
    assert paystack["momo"]["provider"] == "mtn" and paystack["momo"]["phone"].startswith("0")
    ref = r.data["payment"]["reference"]
    order_id = r.data["order"]["id"]
    again = api.post(f"{SHOP}/orders/{order_id}/pay/", {"method": "momo"}, format="json")
    new_ref = again.data["payment"]["reference"]
    assert new_ref != ref and Payment.objects.get(paystack_reference=ref).status == "abandoned"
    pay = Payment.objects.get(paystack_reference=new_ref)
    monkeypatch.setattr("apps.orders.paystack.verify_transaction",
                        lambda ref: {"status": "success", "amount": int(pay.amount * 100),
                                     "currency": "GHS", "channel": "mobile_money",
                                     "authorization": {"bank": "MTN"}})
    s = api.get(f"{SHOP}/payments/{new_ref}/").data
    assert s["status"] == "success"
    o = Order.objects.get(id=order_id)
    assert o.escrow_state == "held"


def test_amount_mismatch_holds_and_duplicate_refunds(campaign_factory, customer_factory):
    c, _, _ = _band_campaign(campaign_factory, "S103")
    cust = customer_factory("0245590003")
    from apps.orders import services as osvc
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id, quantity=1)
    assert pay_flow.confirm_from_paystack(pay, {"amount": 100, "currency": "GHS"}) is False
    order.refresh_from_db()
    assert order.is_held and order.escrow_state == "pending"
    order2 = paid_order(customer_factory("0245590004"), c)
    extra = Payment.objects.create(order=order2, channel="mobile_money", amount=order2.total_amount,
                                   idempotency_key="dup-1", paystack_reference="eks_dup1")
    pay_flow.confirm_from_paystack(extra, {"amount": int(extra.amount * 100), "currency": "GHS"})
    assert order2.refunds.filter(amount=order2.total_amount, status="queued").exists()


def test_saved_card_and_transfer(api, campaign_factory, customer_factory):
    c, _, _ = _band_campaign(campaign_factory, "S104")
    cust = customer_factory("0245590005")
    from apps.orders import services as osvc
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id, quantity=1)
    pay_flow.confirm_from_paystack(pay, {
        "amount": int(pay.amount * 100), "currency": "GHS", "channel": "card",
        "authorization": {"authorization_code": "AUTH_1", "reusable": True, "signature": "SIG_1",
                          "card_type": "visa", "last4": "4291", "exp_month": "04",
                          "exp_year": "2028", "channel": "card"}})
    api.force_authenticate(user=cust)
    cards = api.get(f"{SHOP}/payment-methods/").data
    assert cards[0]["last4"] == "4291" and "authorization_code" not in cards[0]
    assert SavedCard.objects.filter(customer=cust).count() == 1
    r = api.post(f"{SHOP}/orders/", {"campaign_id": str(c.id), "quantity": 1,
                                     "region": "Greater Accra", "method": "transfer"}, format="json")
    assert r.data["payment"]["transfer"]["account_number"] == "1234567890"


def test_shop_campaign_fields_facets_buyers(api, campaign_factory, customer_factory):
    c, t1, _ = _band_campaign(campaign_factory, "S105")
    c.product.local_retail_ref = Decimal("9999.00")
    c.product.save(update_fields=["local_retail_ref"])
    ama = customer_factory("0245590006")
    ama.full_name = "Ama Kyei"
    ama.save(update_fields=["full_name"])
    paid_order(ama, c)
    d = api.get(f"{SHOP}/campaigns/{c.id}/").data
    assert d["current_tier_id"] == str(t1.id) and d["retail_price_ghs"] == "9999.00"
    assert d["buyers_count"] == 1 and d["tiers"][0]["state"] == "current"
    assert d["estimated_delivery"]["from"] <= d["estimated_delivery"]["to"]
    f = api.get(f"{SHOP}/campaigns/facets/").data
    assert f["total"] >= 1 and "near_moq" in f["status_groups"]
    b = api.get(f"{SHOP}/campaigns/{c.id}/buyers/").data
    assert b[0]["display_name"] == "Ama K."
    found = api.get(f"{SHOP}/campaigns/", {"search": c.product.title[:5],
                                           "ordering": "closest_to_moq"}).data
    assert found["count"] >= 1


def test_product_request_progress(api, owner, customer_factory, campaign_factory):
    cust = customer_factory("0245590007")
    api.force_authenticate(user=cust)
    ids = []
    for i in range(2):
        who = customer_factory(f"024559001{i}")
        api.force_authenticate(user=who)
        ids.append(api.post(f"{SHOP}/product-requests/", {"product_text": "Air fryer 6L"},
                            format="json").data["id"])
    api.force_authenticate(user=owner)
    api.post(f"/api/v1/engagement/product-requests/{ids[0]}/merge/", {"ids": ids[1:]},
             format="json")
    c = campaign_factory("S106", moq=10)
    r = api.patch(f"/api/v1/engagement/product-requests/{ids[0]}/", {"campaign": str(c.id)},
                  format="json")
    assert r.status_code == 200 and r.data["people_asking"] == 2
    api.force_authenticate(user=who)
    mine = api.get(f"{SHOP}/product-requests/").data["results"][0]
    assert mine["status"] == "open" and mine["campaign"]["code"] == c.code


def test_notifications_unread(api, customer_factory):
    from apps.notifications.models import FeedItem
    cust = customer_factory("0245590020")
    FeedItem.objects.create(customer=cust, kind="account", category="account", title="hi",
                            dedupe_key="t-unread-1")
    api.force_authenticate(user=cust)
    assert api.get(f"{SHOP}/notifications/unread-count/").data["unread"] == 1
    assert api.post(f"{SHOP}/notifications/read-all/").data["marked"] == 1
