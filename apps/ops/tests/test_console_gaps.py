"""Console design pass: backend gaps (see CHANGES-console-gaps.md)."""
from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.common.models import OutboxEvent
from apps.finance.models import Refund
from apps.fulfillment import services as fsvc
from apps.notifications.engine import send_queued
from apps.notifications.models import Notification
from apps.notifications.tests.conftest import paid_order
from apps.orders import services as osvc
from apps.orders.models import Order, OrderEvent, Payment

pytestmark = pytest.mark.django_db

O = "/api/v1/orders"
C = "/api/v1/campaigns/campaigns"


@pytest.fixture(autouse=True)
def _mock_paystack(monkeypatch):
    monkeypatch.setattr("apps.orders.paystack.initialize_transaction",
                        lambda **kw: {"authorization_url": f"https://pay.test/{kw['reference']}",
                                      "access_code": "AC_test"})


def _staff(api, user):
    api.force_authenticate(user=user)
    return api


def _notify_events(template):
    return [e for e in OutboxEvent.objects.filter(topic="notify.customers")
            if e.payload.get("template") == template]


# --- change quantity ---------------------------------------------------------
def test_change_quantity_increase_counts_only_after_payment(api, owner, campaign_factory,
                                                            customer_factory):
    c = campaign_factory("G001", moq=100)
    order = paid_order(customer_factory("0245520001"), c, qty=2)
    _staff(api, owner)
    r = api.post(f"{O}/{order.id}/change-quantity/", {"quantity": 3}, format="json",
                 HTTP_IDEMPOTENCY_KEY="dlg-1")
    assert r.status_code == 200, r.data
    assert r.data["payment_link"].startswith("https://pay.test/")
    assert r.data["refund_code"] is None
    assert Decimal(r.data["new_total"]) == Decimal("12750.00")
    c.refresh_from_db()
    order.refresh_from_db()
    assert c.committed_units == 2 and order.quantity == 2     # not yet paid

    replay = api.post(f"{O}/{order.id}/change-quantity/", {"quantity": 3}, format="json",
                      HTTP_IDEMPOTENCY_KEY="dlg-1")
    assert replay.status_code == 200 and replay.data == r.data
    top_ups = Payment.objects.filter(order=order, quantity_delta__gt=0)
    assert top_ups.count() == 1

    osvc.confirm_payment(top_ups.get().id)
    c.refresh_from_db()
    order.refresh_from_db()
    assert c.committed_units == 3 and order.quantity == 3
    assert order.total_amount == Decimal("12750.00")
    assert order.items.get().quantity == 3


def test_change_quantity_decrease_queues_refund(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G002", moq=100)
    order = paid_order(customer_factory("0245520002"), c, qty=3)
    r = _staff(api, owner).post(f"{O}/{order.id}/change-quantity/", {"quantity": 1},
                                format="json")
    assert r.status_code == 200, r.data
    assert r.data["payment_link"] is None and r.data["refund_code"].startswith("RF-")
    refund = Refund.objects.get(code=r.data["refund_code"])
    assert refund.amount == Decimal("8500.00") and refund.status == "queued"
    order.refresh_from_db()
    c.refresh_from_db()
    assert order.quantity == 1 and order.total_amount == Decimal("4250.00")
    assert order.status == "awaiting_moq" and order.escrow_state == "held"
    assert c.committed_units == 1
    assert _notify_events("quantity_changed")


def test_change_quantity_respects_per_buyer_cap(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G003", moq=100)
    c.per_buyer_cap = 2
    c.save(update_fields=["per_buyer_cap"])
    order = paid_order(customer_factory("0245520003"), c, qty=1)
    r = _staff(api, owner).post(f"{O}/{order.id}/change-quantity/", {"quantity": 3},
                                format="json")
    assert r.status_code == 400 and "quantity" in r.data


# --- staff cancel ------------------------------------------------------------
def test_staff_cancel_to_original(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G010", moq=100)
    order = paid_order(customer_factory("0245520010"), c)
    r = _staff(api, owner).post(f"{O}/{order.id}/cancel/",
                                {"reason": "Buyer asked to cancel on WhatsApp",
                                 "refund_to": "original", "notify_buyer": True},
                                format="json")
    assert r.status_code == 201, r.data
    order.refresh_from_db()
    assert order.status == "cancelled" and order.escrow_state == "refunded"
    ev = OrderEvent.objects.get(order=order, type="cancelled_by_staff")
    assert ev.actor_id == owner.id and "WhatsApp" in ev.description
    assert _notify_events("order_cancelled_staff")
    assert not OutboxEvent.objects.filter(topic="refund.queued").exists()   # no double SMS


def test_staff_cancel_to_wallet_needs_money_role(api, staff_factory, owner, campaign_factory,
                                                 customer_factory):
    c = campaign_factory("G011", moq=100)
    cust = customer_factory("0245520011")
    order = paid_order(cust, c)
    ops = staff_factory("ops@e.test", "Ops manager")
    r = _staff(api, ops).post(f"{O}/{order.id}/cancel/", {"refund_to": "wallet"},
                              format="json")
    assert r.status_code == 403
    r = _staff(api, owner).post(f"{O}/{order.id}/cancel/", {"refund_to": "wallet"},
                                format="json")
    assert r.status_code == 201
    cust.refresh_from_db()
    assert cust.wallet_balance == Decimal("4250.00")


def test_customer_cancel_foreign_or_unknown_order_is_404(api, campaign_factory,
                                                         customer_factory):
    c = campaign_factory("G012", moq=100)
    mine = customer_factory("0245520012")
    theirs = paid_order(customer_factory("0245520013"), c)
    api.force_authenticate(user=mine)
    assert api.post(f"/api/v1/shop/orders/{theirs.id}/cancel/", {}).status_code == 404
    import uuid
    assert api.post(f"/api/v1/shop/orders/{uuid.uuid4()}/cancel/", {}).status_code == 404


# --- order list: search, filters, facets, new fields -------------------------
def test_order_search_by_phone_and_filters(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G020", moq=100)
    a = paid_order(customer_factory("0245517788"), c)
    paid_order(customer_factory("0205550000"), c)
    _staff(api, owner)
    for q in ("024 551 7788", "0245517788", "+233245517788"):
        rows = api.get(f"{O}/", {"search": q}).data["results"]
        assert [r["id"] for r in rows] == [str(a.id)], q
    today = timezone.now().date().isoformat()
    assert api.get(f"{O}/", {"created_after": today}).data["count"] == 2
    api.post(f"{O}/{a.id}/cancel/", {}, format="json")
    assert api.get(f"{O}/", {"refund_open": "true"}).data["count"] == 1
    facets = api.get(f"{O}/facets/", {"status": "cancelled"}).data   # status is ignored
    assert facets["total"] == 2 and facets["by_status"]["cancelled"] == 1
    assert facets["refund_open"] == 1
    detail = api.get(f"{O}/{a.id}/").data
    assert detail["refund_status"] == "queued"
    assert detail["next_action"]["code"] == "approve_refund"
    assert detail["product_title"] and detail["tier_sequence"] == 1


def test_order_shows_po_after_issue(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G021", moq=1)
    order = paid_order(customer_factory("0245520021"), c)
    c.refresh_from_db()
    po = fsvc.release_and_issue_po(c.id, owner)
    row = _staff(api, owner).get(f"{O}/{order.id}/").data
    assert row["po_code"] == po.code and row["purchase_order_id"] == str(po.id)
    assert row["next_action"]["code"] == "chase_supplier"


def test_hold_with_note_and_notify(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G022", moq=100)
    order = paid_order(customer_factory("0245520022"), c)
    r = _staff(api, owner).post(f"{O}/{order.id}/hold/",
                                {"held": True, "reason": "Address check",
                                 "reason_code": "address", "note": "Rider couldn't find it",
                                 "notify_buyer": True}, format="json")
    assert r.status_code == 200 and r.data["hold_reason_code"] == "address"
    ev = OrderEvent.objects.get(order=order, type="held")
    assert "Rider couldn't find it" in ev.description
    assert _notify_events("on_hold")


# --- MOQ queue + PO preview -------------------------------------------------
def test_ready_for_po_and_preview(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G030", moq=1)
    c.supplier_unit_cost_cny = Decimal("3000.00")
    c.variant_label = "220V GH plug"
    c.save(update_fields=["supplier_unit_cost_cny", "variant_label"])
    paid_order(customer_factory("0245520030"), c)
    _staff(api, owner)
    ids = [r["id"] for r in api.get(f"{C}/", {"ready_for_po": "true"}).data["results"]]
    assert str(c.id) in ids
    p = api.get("/api/v1/fulfillment/purchase-orders/preview/", {"campaign_id": str(c.id)})
    assert p.status_code == 200, p.data
    assert p.data["orders_count"] == 1 and p.data["cost_split"] is True
    assert p.data["lines"][0]["description"].endswith("220V GH plug")
    assert Decimal(p.data["freight_duty_est_ghs"]) > 0
    po = fsvc.release_and_issue_po(c.id, owner)
    assert po.total_cny == Decimal("3000.00")                 # supplier price, not landed
    ids = [r["id"] for r in api.get(f"{C}/", {"ready_for_po": "true"}).data["results"]]
    assert str(c.id) not in ids
    row = api.get(f"{C}/{c.id}/").data
    assert row["po_issued"] is True and row["po_code"] == po.code


def test_unknown_ids_are_404(api, owner):
    import uuid
    _staff(api, owner)
    assert api.post("/api/v1/fulfillment/purchase-orders/issue/",
                    {"campaign_id": str(uuid.uuid4())}, format="json").status_code == 404
    assert api.post(f"/api/v1/fulfillment/shipments/{uuid.uuid4()}/last-mile/",
                    {"courier": "Bolt"}, format="json").status_code == 404


# --- messaging ---------------------------------------------------------------
def test_message_buyer_logs_and_sends(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G040", moq=100)
    cust = customer_factory("0245520040")
    order = paid_order(cust, c)
    r = _staff(api, owner).post(f"/api/v1/engagement/customers/{cust.id}/message/",
                                {"channel": "sms", "body": "Hi, about your order",
                                 "order_id": str(order.id)}, format="json")
    assert r.status_code == 201 and r.data["status"] == "queued"
    n = Notification.objects.get(id=r.data["notification_id"])
    assert n.related_order_id == order.id
    assert OrderEvent.objects.filter(order=order, type="message_sent").exists()
    send_queued()
    n.refresh_from_db()
    assert n.status == "sent"


def test_nudge_selected_and_scheduled(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G041", moq=100)
    a = customer_factory("0245520041")
    paid_order(a, c)
    paid_order(customer_factory("0245520042"), c)
    later = timezone.now() + timedelta(hours=2)
    r = _staff(api, owner).post(f"{C}/{c.id}/nudge/",
                                {"channels": ["sms"], "body": "Only 3 left!",
                                 "customer_ids": [str(a.id)],
                                 "send_at": later.isoformat()}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["queued"]["sms"] == 1 and r.data["scheduled_for"]
    n = Notification.objects.get(dedupe_key__startswith=f"nudge:{c.id}:")
    assert n.body == "Only 3 left!" and n.recipient_id == a.id
    send_queued()
    n.refresh_from_db()
    assert n.status == "queued"                               # not due yet
    rows = api.get(f"{C}/{c.id}/audiences/").data
    assert next(x for x in rows if x["key"] == "participants")["size"] == 2


def test_extend_deadline_notifies(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("G042", moq=100)
    paid_order(customer_factory("0245520043"), c)
    r = _staff(api, owner).post(f"{C}/{c.id}/extend-deadline/",
                                {"new_deadline": (c.deadline + timedelta(days=3)).isoformat(),
                                 "notify_buyers": True}, format="json")
    assert r.status_code == 200 and r.data["extensions_remaining"] == 0
    assert _notify_events("deadline_extended")


# --- search / schedules / couriers / last mile ------------------------------
def test_global_search_phone_and_reference(api, owner, staff_factory, campaign_factory,
                                           customer_factory):
    c = campaign_factory("G050", moq=100)
    order = paid_order(customer_factory("0245517788"), c)
    Payment.objects.filter(order=order).update(provider_reference="MM-8841-2Q7")
    r = _staff(api, owner).get("/api/v1/ops/search/", {"q": "024 551 7788"})
    groups = {g["group"]: g for g in r.data["groups"]}
    assert {"customers", "orders", "transactions"} <= set(groups)
    assert groups["orders"]["hits"][0]["code"] == order.code
    r = api.get("/api/v1/ops/search/", {"q": "MM-8841-2Q7"})
    tx = next(g for g in r.data["groups"] if g["group"] == "transactions")
    hit = tx["hits"][0]
    assert hit["meta"] == "+₵4,250" and hit["meta_tone"] == "good"
    assert hit["status"] is None                      # received money needs no status pill
    assert order.code in hit["subtitle"]               # which order the payment was for
    warehouse = staff_factory("wh@e.test", "Warehouse")
    r = _staff(api, warehouse).get("/api/v1/ops/search/", {"q": "024 551 7788"})
    assert all(g["group"] in ("purchase_orders", "shipments") for g in r.data["groups"])


def test_report_schedule_crud(api, owner):
    _staff(api, owner)
    body = {"report": "campaign-success", "frequency": "weekly", "weekday": "monday",
            "day_of_month": None, "time": "07:00", "timezone": "GMT",
            "recipients": ["kwesi@ekatostore.co"], "attachments": ["pdf", "csv"]}
    r = api.post("/api/v1/ops/reports/schedules/", body, format="json")
    assert r.status_code == 201, r.data
    assert r.data["time"] == "07:00" and r.data["next_run_at"]
    bad = dict(body, frequency="monthly")
    assert api.post("/api/v1/ops/reports/schedules/", bad,
                    format="json").status_code == 400      # day_of_month missing
    assert len(api.get("/api/v1/ops/reports/schedules/").data) == 1
    assert api.delete(f"/api/v1/ops/reports/schedules/{r.data['id']}/").status_code == 204


def test_last_mile_partial_run(api, owner, campaign_factory, customer_factory):
    from apps.fulfillment.models import Courier, LastMileBooking
    Courier.objects.create(name="Bolt Drive", contracted=True)
    c = campaign_factory("G060", moq=1)
    order = paid_order(customer_factory("0245520060"), c)
    c.refresh_from_db()
    po = fsvc.release_and_issue_po(c.id, owner)
    ship = fsvc.create_shipment(mode="sea", route_origin="Guangzhou", route_destination="Tema",
                                po_ids=[po.id], actor=owner, warehouse_location="Spintex")
    _staff(api, owner)
    assert api.get("/api/v1/fulfillment/couriers/").data[0]["name"] == "Bolt Drive"
    r = api.post(f"/api/v1/fulfillment/shipments/{ship.id}/last-mile/",
                 {"courier": "Bolt Drive", "order_ids": [str(order.id)],
                  "pickup_window": "2026-10-02T09:00:00Z/2026-10-02T12:00:00Z",
                  "quoted_cost": "45.00", "notify_buyers": True}, format="json")
    assert r.status_code == 201, r.data
    b = LastMileBooking.objects.get(id=r.data["id"])
    assert b.order_id == order.id and b.quoted_cost == Decimal("45.00") and b.pickup_end
    assert _notify_events("delivery_today")
    assert Order.objects.get(id=order.id).shipment_id == ship.id
