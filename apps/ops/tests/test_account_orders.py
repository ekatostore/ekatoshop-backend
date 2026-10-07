"""Account, orders, tracking, receipts & notifications (A1–A16)."""
from decimal import Decimal

import pytest

from apps.notifications.tests.conftest import paid_order
from apps.orders.models import MethodVerification, SavedMomo

pytestmark = pytest.mark.django_db
SHOP = "/api/v1/shop"


def test_refund_goes_back_to_the_paying_payment(campaign_factory, customer_factory, owner):
    from apps.finance import services as fin
    c = campaign_factory("A201", moq=10)
    o = paid_order(customer_factory("0245600001"), c)
    refund = fin.cancel_order(o, o.customer)
    fin.process_refund(refund.id, owner)
    refund.refresh_from_db()
    t = refund.transfer
    assert t.destination == "original" and t.source_payment.order_id == o.id
    assert t.paystack_transfer_code.startswith("RFD_")
    fin.paystack_refund_event("refund.processed", {"id": int(t.paystack_transfer_code[4:])})
    refund.refresh_from_db()
    assert refund.status == "completed"


def test_momo_wallet_verification(api, monkeypatch, customer_factory):
    cust = customer_factory("0245600002")
    monkeypatch.setattr("apps.orders.paystack.charge_mobile_money",
                        lambda **kw: {"status": "pay_offline", "display_text": "Approve"})
    api.force_authenticate(user=cust)
    r = api.post(f"{SHOP}/payment-methods/momo/", {"phone": "0245600002"}, format="json")
    assert r.status_code == 201 and r.data["charge_status"] == "pay_offline"
    ref = r.data["reference"]
    monkeypatch.setattr("apps.orders.paystack.verify_transaction",
                        lambda ref: {"status": "success", "amount": 100, "currency": "GHS",
                                     "authorization": {"account_name": "AMA KYEI"}})
    s = api.get(f"{SHOP}/payment-methods/verifications/{ref}/").data
    assert s["status"] == "success"
    w = SavedMomo.objects.get(customer=cust)
    assert w.verified_at and w.is_default
    assert MethodVerification.objects.get(reference=ref).refunded is True
    methods = api.get(f"{SHOP}/payment-methods/").data
    assert methods[0]["type"] == "momo" and methods[0]["provider"] == "MTN MoMo"


def test_feed_prefs_and_read(api, customer_factory):
    from apps.notifications.feed import write
    from apps.notifications.models import FeedItem
    cust = customer_factory("0245600003")
    write(event_id=1, topic="refund.queued", template_key="refund.queued", customer=cust,
          ctx={}, related={}, body="Your refund RF-1 is on its way")
    write(event_id=1, topic="refund.queued", template_key="refund.queued", customer=cust,
          ctx={}, related={}, body="dup")                        # same event -> one item
    assert FeedItem.objects.filter(customer=cust).count() == 1
    api.force_authenticate(user=cust)
    feed = api.get(f"{SHOP}/notifications/", {"category": "refunds"}).data["results"]
    assert feed[0]["kind"] == "refund_queued"
    assert api.get(f"{SHOP}/notifications/unread-count/").data["unread"] == 1
    assert api.post(f"{SHOP}/notifications/{feed[0]['id']}/read/").status_code == 204
    assert api.get(f"{SHOP}/notifications/unread-count/").data["unread"] == 0
    p = api.patch(f"{SHOP}/me/notification-prefs/", {"shipping_updates": False},
                  format="json").data
    assert p["shipping_updates"] is False and p["moq_reached"] is True


def test_order_detail_list_counts_and_receipt(api, campaign_factory, customer_factory):
    c = campaign_factory("A204", moq=10)
    cust = customer_factory("0245600004")
    o = paid_order(cust, c)
    api.force_authenticate(user=cust)
    d = api.get(f"{SHOP}/orders/{o.id}/").data
    assert d["status_label"].startswith("Waiting for MOQ")
    assert d["timeline"][0]["stage"] == "joined" and d["campaign_card"]["code"] == c.code
    assert api.get(f"{SHOP}/orders/counts/").data["open"] == 1
    assert api.get(f"{SHOP}/orders/", {"group": "completed"}).data["count"] == 0
    r = api.get(f"{SHOP}/orders/{o.id}/receipt/").data
    assert r["number"] == f"RC-{o.code}" and "not a GRA VAT invoice" in r["document"]
    pdf = api.get(f"{SHOP}/orders/{o.id}/receipt/pdf/")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    t = api.get(f"{SHOP}/orders/{o.id}/tracking/").data
    assert t["stages"] == [] and t["detail"] == "Not yet shipped."


def test_ship_to_change_credits_cheaper_fee(api, campaign_factory, customer_factory):
    from apps.engagement.models import CustomerAddress
    from apps.orders import services as osvc
    c = campaign_factory("A205", moq=10)
    cust = customer_factory("0245600005")
    far = CustomerAddress.objects.create(customer=cust, line1="1 Rd", region="Ashanti")
    near = CustomerAddress.objects.create(customer=cust, line1="2 Rd", region="Greater Accra")
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id, quantity=1, address=far)
    osvc.confirm_payment(pay.id)
    api.force_authenticate(user=cust)
    r = api.patch(f"{SHOP}/orders/{order.id}/ship-to/", {"address_id": str(near.id)},
                  format="json")
    # medium item, region only: Ashanti (rest of Ghana) 180 -> Greater Accra (outskirts) 90
    assert r.status_code == 200 and Decimal(r.data["wallet_credited"]) == Decimal("90.00")
    cust.refresh_from_db()
    assert cust.wallet_balance == Decimal("90.00")
    back = api.patch(f"{SHOP}/orders/{order.id}/ship-to/", {"address_id": str(far.id)},
                     format="json")                     # the 90 credit pays the difference
    assert back.status_code == 200 and back.data["wallet_used"] == "90.00"
    cust.refresh_from_db()
    assert cust.wallet_balance == Decimal("0.00")


def test_cancel_after_moq_is_409(api, campaign_factory, customer_factory):
    from apps.campaigns.models import Campaign
    c = campaign_factory("A206", moq=10)
    cust = customer_factory("0245600006")
    o = paid_order(cust, c)
    Campaign.objects.filter(pk=c.pk).update(status="target_met")
    api.force_authenticate(user=cust)
    r = api.post(f"{SHOP}/orders/{o.id}/cancel/", {}, format="json")
    assert r.status_code == 409 and r.data["code"] == "cancel_closed"


def test_change_phone_and_summary(api, monkeypatch, customer_factory):
    import re
    box = {}
    monkeypatch.setattr("apps.accounts.notifications.send_sms",
                        lambda to, msg: box.update(code=re.search(r"\b(\d{6})\b", msg).group(1)))
    cust = customer_factory("0245600007")
    api.force_authenticate(user=cust)
    assert api.post("/api/v1/auth/customer/change-phone/", {"phone": "0205600007"},
                    format="json").status_code == 200
    r = api.post("/api/v1/auth/customer/change-phone/verify/", {"code": box["code"]},
                 format="json")
    assert r.status_code == 200 and r.data["phone"] == "+233205600007"
    s = api.get(f"{SHOP}/me/summary/").data
    assert {"open_orders", "saved_count", "saved_vs_retail_ghs"} <= set(s)
    # size x zone: a region alone in Greater Accra prices as the outskirts (medium item)
    assert api.get(f"{SHOP}/delivery-fee/", {"region": "Greater Accra"}).data["fee"] == "90.00"
    assert len(api.get(f"{SHOP}/regions/").data) == 16


def test_pricier_address_waits_for_payment_then_applies(api, monkeypatch, campaign_factory,
                                                        customer_factory):
    from apps.engagement.models import CustomerAddress
    from apps.orders import payments as pay_flow
    from apps.orders import services as osvc
    from apps.orders.models import Order, Payment
    c = campaign_factory("A207", moq=10)
    cust = customer_factory("0245600008")
    near = CustomerAddress.objects.create(customer=cust, line1="1", region="Greater Accra",
                                          area="Osu")
    far = CustomerAddress.objects.create(customer=cust, line1="2", region="Ashanti", area="Adum")
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id, quantity=1, address=near)
    osvc.confirm_payment(pay.id)
    api.force_authenticate(user=cust)
    r = api.patch(f"{SHOP}/orders/{order.id}/ship-to/", {"address_id": str(far.id)},
                  format="json")
    # medium item: Osu (Central Accra) GHS 60 -> Adum (Kumasi) GHS 120
    assert r.status_code == 402 and r.data["amount_due"] == "60.00"
    assert Order.objects.get(id=order.id).ship_to_snapshot["area"] == "Osu"   # not yet
    monkeypatch.setattr("apps.orders.paystack.charge_mobile_money",
                        lambda **kw: {"status": "pay_offline"})
    p = api.post(f"{SHOP}/orders/{order.id}/pay/", {"method": "momo", "purpose": "delivery"},
                 format="json")
    top = Payment.objects.get(paystack_reference=p.data["payment"]["reference"])
    assert top.purpose == "delivery" and top.amount == Decimal("60.00")
    assert pay_flow.confirm_from_paystack(top, {"amount": 6000, "currency": "GHS"}) is True
    o = Order.objects.get(id=order.id)
    assert o.ship_to_snapshot["area"] == "Adum" and o.delivery_fee == Decimal("120.00")
    assert not o.refunds.exists()                        # not mistaken for a duplicate


def test_split_refund_across_order_and_topup(campaign_factory, customer_factory, owner):
    from apps.engagement.models import CustomerAddress
    from apps.finance import services as fin
    from apps.orders import payments as pay_flow
    from apps.orders import services as osvc
    from apps.orders.models import Order, Payment
    from apps.orders.shipto import change_ship_to
    c = campaign_factory("A208", moq=10)
    cust = customer_factory("0245600009")
    near = CustomerAddress.objects.create(customer=cust, line1="1", region="Greater Accra")
    far = CustomerAddress.objects.create(customer=cust, line1="2", region="Ashanti")
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id, quantity=1, address=near)
    osvc.confirm_payment(pay.id)
    change_ship_to(order, cust, far.id)
    top = Payment.objects.create(order=order, channel="mobile_money", amount=Decimal("90.00"),
                                 purpose="delivery", idempotency_key="t-split",
                                 paystack_reference="eks_split_top")
    pay_flow.confirm_from_paystack(top, {"amount": 9000, "currency": "GHS"})
    order = Order.objects.get(id=order.id)
    refund = fin.cancel_order(order, cust)
    fin.process_refund(refund.id, owner)
    pay.refresh_from_db()
    parts = list(refund.parts.order_by("amount"))
    assert [p.amount for p in parts] == [Decimal("90.00"), pay.amount]
    fin.paystack_refund_event("refund.processed", {"id": int(parts[0].paystack_transfer_code[4:])})
    refund.refresh_from_db()
    assert refund.status == "processing"                 # one part still in flight
    fin.paystack_refund_event("refund.processed", {"id": int(parts[1].paystack_transfer_code[4:])})
    refund.refresh_from_db()
    assert refund.status == "completed"
