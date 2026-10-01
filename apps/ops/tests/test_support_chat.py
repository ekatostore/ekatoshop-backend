"""Help, support chat and failed refunds (H1–H12)."""
from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.engagement.models import SupportMessage, SupportThread
from apps.notifications.tests.conftest import paid_order

pytestmark = pytest.mark.django_db
S = "/api/v1/shop/support"
CLOUD = {"CLOUDINARY_CLOUD_NAME": "demo", "CLOUDINARY_UPLOAD_FOLDER": "ekatostore"}


def _photo(cust, name="p.jpg"):
    return {"url": f"https://res.cloudinary.com/demo/image/upload/v1/ekatostore/support/{cust.id}/{name}",
            "name": name, "content_type": "image/jpeg", "size": 20000}


def test_customer_cannot_pose_as_staff_and_limits(api, customer_factory):
    cust = customer_factory("0245610001")
    api.force_authenticate(user=cust)
    t = api.post(f"{S}/", {"topic": "other", "body": "Hi"}, format="json").data
    r = api.post(f"{S}/{t['id']}/reply/", {"body": "I am Gifty", "author_type": "staff",
                                           "author_staff": "00000000-0000-0000-0000-000000000000"},
                 format="json")
    assert r.status_code == 201 and r.data["author_type"] == "customer" and r.data["author_name"] is None
    m = SupportMessage.objects.get(id=r.data["id"])
    assert m.author_type == "customer" and m.author_staff_id is None
    long = api.post(f"{S}/{t['id']}/reply/", {"body": "x" * 4001}, format="json")
    assert long.status_code == 400
    for _ in range(6):
        api.post(f"{S}/{t['id']}/reply/", {"body": "again"}, format="json")
    assert api.post(f"{S}/{t['id']}/reply/", {"body": "more"}, format="json").status_code == 429


def test_start_dedupes_and_live_updates(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("H201", moq=10)
    cust = customer_factory("0245610002")
    o = paid_order(cust, c)
    api.force_authenticate(user=cust)
    a = api.post(f"{S}/", {"topic": "delivery", "order": str(o.id), "body": "Where is it?",
                           "client_id": "c-1"}, format="json")
    assert a.status_code == 201 and a.data["subject"] == f"Delivery for {o.code}"
    assert a.data["context"]["order_code"] == o.code
    b = api.post(f"{S}/", {"topic": "delivery", "order": str(o.id), "body": "Hello?"},
                 format="json")
    assert b.status_code == 200 and b.data["existing"] is True and b.data["id"] == a.data["id"]
    last_id = b.data["messages"][-1]["id"]
    api.force_authenticate(user=owner)
    api.post(f"/api/v1/engagement/support/{a.data['id']}/reply/",
             {"body": "It's at Tema port", "kind": "text"}, format="json")
    api.force_authenticate(user=cust)
    new = api.get(f"{S}/{a.data['id']}/messages/", {"after": last_id}).data
    assert len(new) == 1 and new[0]["author_name"] == owner.full_name.split()[0]
    assert api.get(f"{S}/unread-count/").data["unread"] == 1
    assert api.post(f"{S}/{a.data['id']}/read/").data["marked"] == 1
    rows = api.get(f"{S}/", {"status": "open"}).data["results"]
    assert rows[0]["status_label"] == "Waiting for you" and rows[0]["unread_count"] == 0
    from apps.notifications.models import FeedItem
    assert FeedItem.objects.filter(customer=cust, kind="support_reply").exists()


@override_settings(**CLOUD)
def test_damage_report_window_and_photo(api, campaign_factory, customer_factory):
    from apps.orders.models import Order
    c = campaign_factory("H203", moq=10)
    cust = customer_factory("0245610003")
    o = paid_order(cust, c)
    Order.objects.filter(pk=o.pk).update(status="delivered", delivered_at=timezone.now())
    api.force_authenticate(user=cust)
    no_photo = api.post(f"{S}/", {"topic": "damaged", "order": str(o.id), "body": "Cracked"},
                        format="json")
    assert no_photo.status_code == 400
    foreign = api.post(f"{S}/", {"topic": "damaged", "order": str(o.id), "body": "x",
                                 "attachments": [{**_photo(cust), "url": "https://evil.test/x.jpg"}]},
                       format="json")
    assert foreign.status_code == 400
    ok = api.post(f"{S}/", {"topic": "damaged", "order": str(o.id), "body": "Cracked",
                            "attachments": [_photo(cust)]}, format="json")
    assert ok.status_code == 201
    assert "/upload/c_limit,w_2000,q_auto,f_auto/" in ok.data["messages"][0]["attachments"][0]["url"]
    Order.objects.filter(pk=o.pk).update(delivered_at=timezone.now() - timedelta(hours=49))
    late = api.post(f"{S}/", {"topic": "damaged", "order": str(o.id), "body": "x",
                              "attachments": [_photo(cust, "b.jpg")]}, format="json")
    SupportThread.objects.filter(topic="damaged").update(status="resolved")
    late = api.post(f"{S}/", {"topic": "damaged", "order": str(o.id), "body": "x",
                              "attachments": [_photo(cust, "b.jpg")]}, format="json")
    assert late.status_code == 409 and late.data["code"] == "window_closed"


def test_failed_refund_opens_ticket_and_store_credit(api, campaign_factory, customer_factory,
                                                     owner):
    from apps.finance import services as fin
    c = campaign_factory("H204", moq=10)
    cust = customer_factory("0245610004")
    o = paid_order(cust, c)
    refund = fin.cancel_order(o, cust)
    fin.process_refund(refund.id, owner)
    refund.refresh_from_db()
    fin.fail_refund(refund.transfer.reference, reason="Account not registered for mobile money")
    api.force_authenticate(user=cust)
    r = api.get(f"/api/v1/shop/refunds/{refund.id}/").data
    assert r["status"] == "failed" and r["next_action"] == "contact_support"
    assert r["failure"]["message"] and r["ticket"]["id"]
    t = SupportThread.objects.get(id=r["ticket"]["id"])
    assert t.refund_id == refund.id and t.messages.filter(kind="event").exists()
    sc = api.post(f"/api/v1/shop/refunds/{refund.id}/accept-store-credit/").data
    assert sc["status"] == "completed" and "wallet_balance" in sc
    assert t.messages.filter(kind="event", body__contains="store credit").exists()


def test_config_support_block(api):
    cfg = api.get("/api/v1/shop/config/").data
    assert cfg["support"]["hours"]["open"] == "08:00" and cfg["damage_report_hours"] == 48
    assert cfg["support"]["reply_within_minutes"] == 120
