"""Catalog / CRM / messaging / analytics gaps (see CHANGES-catalog-crm-gaps.md)."""
from decimal import Decimal

import pytest

from apps.catalog.models import Category, DutyClass, Product
from apps.notifications.engine import pick_translation, sms_segments
from apps.notifications.models import MessageTemplate, MessageTemplateTranslation
from apps.notifications.tests.conftest import paid_order
from apps.orders.models import Order

pytestmark = pytest.mark.django_db
CAT = "/api/v1/catalog"


def test_subcategory_inherits_duty_and_delete_is_protected(api, owner, campaign_factory):
    c = campaign_factory("K001", moq=10)
    api.force_authenticate(user=owner)
    parent = c.category
    r = api.post(f"{CAT}/categories/", {"name": "Air fryers", "parent": str(parent.id)},
                 format="json")
    assert r.status_code == 201, r.data
    assert r.data["duty_class_inherited"] is True
    assert r.data["effective_duty_class"] == str(parent.duty_class_id)
    assert api.post(f"{CAT}/categories/", {"name": "Orphan"}, format="json").status_code == 400
    d = api.delete(f"{CAT}/categories/{parent.id}/")
    assert d.status_code == 409 and d.data["subcategories"] == 1
    listed = {x["id"]: x for x in api.get(f"{CAT}/categories/").data["results"]}
    assert listed[str(parent.id)]["live_campaign_count"] == 1


def test_category_reorder(api, owner):
    dc = DutyClass.objects.create(name="General", duty_rate=Decimal("10"))
    a = Category.objects.create(name="A", duty_class=dc, sort_order=0)
    b = Category.objects.create(name="B", duty_class=dc, sort_order=1)
    api.force_authenticate(user=owner)
    r = api.post(f"{CAT}/categories/reorder/",
                 {"order": [{"id": str(a.id), "sort_order": 1},
                            {"id": str(b.id), "sort_order": 0, "parent": str(a.id)}]},
                 format="json")
    assert r.status_code == 200, r.data
    b.refresh_from_db()
    assert b.parent_id == a.id and b.sort_order == 0
    bad = api.post(f"{CAT}/categories/reorder/",
                   {"order": [{"id": str(a.id), "sort_order": 0, "parent": str(b.id)}]},
                   format="json")
    assert bad.status_code == 400          # cycle


def test_product_bulk_import_and_counts(api, owner, campaign_factory):
    c = campaign_factory("K002", moq=10)
    api.force_authenticate(user=owner)
    rows = [{"sku_code": "NEW-1", "title": "Kettle", "category": c.category.name,
             "local_retail_ref": "300.00"},
            {"sku_code": c.product.sku_code, "title": "dup", "category": c.category.name}]
    r = api.post(f"{CAT}/products/bulk-import/", {"rows": rows}, format="json")
    assert r.status_code == 201 and r.data["created"] == 1
    assert r.data["failed"][0]["sku"] == c.product.sku_code
    p = api.get(f"{CAT}/products/{c.product.id}/").data
    assert p["campaign_count"] == 1 and p["live_campaign_count"] == 1
    assert Product.objects.get(sku_code="NEW-1").local_retail_ref == Decimal("300.00")


def test_customer_detail_patch_and_activity(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("K003", moq=10)
    cust = customer_factory("0245540001")
    paid_order(cust, c)
    api.force_authenticate(user=owner)
    base = f"/api/v1/engagement/customers/{cust.id}/"
    r = api.patch(base, {"email": "k@example.com", "language": "tw"}, format="json")
    assert r.status_code == 200 and r.data["email"] == "k@example.com"
    assert r.data["payout"]["provider"] == "MTN MoMo" and r.data["referred_count"] == 0
    a = api.post("/api/v1/engagement/addresses/",
                 {"customer": str(cust.id), "line1": "12 Adum Rd", "city": "Kumasi",
                  "delivery_fee": "25.00", "is_default": True}, format="json")
    assert a.status_code == 201
    assert api.get(base).data["addresses"][0]["source"] == "saved"
    assert api.get(f"{base}activity/").data[0]["kind"] in ("payment", "order", "order_event",
                                                          "message")
    n = api.post("/api/v1/engagement/customer-notes/", {"customer": str(cust.id), "body": "hi"},
                 format="json")
    assert n.data["author_name"] == owner.full_name


def test_staff_order_momo_needs_money_role(api, owner, staff_factory, campaign_factory,
                                           customer_factory):
    c = campaign_factory("K004", moq=10)
    cust = customer_factory("0245540002")
    url = f"/api/v1/ops/customers/{cust.id}/orders/"
    body = {"campaign": str(c.id), "quantity": 1,
            "payment": {"method": "momo", "reference": "MM-8846-9XR"}}
    ops = staff_factory("ops3@e.test", "Ops manager")
    api.force_authenticate(user=ops)
    assert api.post(url, body, format="json").status_code == 403
    api.force_authenticate(user=owner)
    r = api.post(url, body, format="json")
    assert r.status_code == 201, r.data
    o = Order.objects.get(id=r.data["id"])
    assert o.escrow_state == "held" and o.placed_via == "staff_whatsapp"
    assert o.payments.get().provider_reference == "MM-8846-9XR"


def test_channel_bodies_and_sms_encoding():
    t = MessageTemplate.objects.create(key="k.test", name="t", channels=["sms", "push"],
                                       state="active")
    MessageTemplateTranslation.objects.create(template=t, language="en", body="default")
    MessageTemplateTranslation.objects.create(template=t, language="en", channel="sms",
                                              body="short sms")
    trs = list(t.translations.all())
    assert pick_translation(trs, "tw", "sms").body == "short sms"
    assert pick_translation(trs, "en", "push").body == "default"
    assert sms_segments("a" * 160) == (1, "gsm7")
    assert sms_segments("₵" + "a" * 70) == (2, "ucs2")


def test_template_sent_30d_and_preview(api, owner, campaign_factory, customer_factory):
    c = campaign_factory("K005", moq=10)
    o = paid_order(customer_factory("0245540003"), c)
    t = MessageTemplate.objects.get(key="on_hold")
    api.force_authenticate(user=owner)
    r = api.post(f"/api/v1/notifications/templates/{t.id}/preview/",
                 {"channel": "sms", "order_id": str(o.id)}, format="json")
    assert r.status_code == 200 and o.code in r.data["body"] and r.data["segments"] >= 1
    rows = api.get("/api/v1/notifications/templates/", {"search": "on_hold"}).data["results"]
    assert rows[0]["sent_30d"] == 0
    assert "cost_per_segment" in api.get("/api/v1/notifications/pricing/").data["sms"]
