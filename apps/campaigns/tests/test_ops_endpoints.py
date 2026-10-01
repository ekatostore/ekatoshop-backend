"""Ops-console additions: list aggregates, per-campaign stats, dashboard summary,
multi-status filter + ordering, nudge (cooldown/idempotency), publish broadcast,
audiences reach, atomic create, campaign export, flier PNG."""
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Customer, Role, StaffUser
from apps.campaigns.enums import CampaignStatus
from apps.campaigns.models import Campaign, CampaignTier, FxRate
from apps.catalog.models import Category, DutyClass, Product, Supplier
from apps.notifications.models import NotificationChannelConfig
from apps.orders.models import Order

pytestmark = pytest.mark.django_db

C = "/api/v1/campaigns/campaigns"


def _world(n_buyers=3, qty=2, price="4600.00"):
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    cat = Category.objects.create(name="Laptops", duty_class=duty, sort_order=1)
    sup = Supplier.objects.create(company_name="Vinsic", min_order_qty=100)
    owner = StaffUser.objects.create_user(email="o@e.test", full_name="O",
                                          password="pw-xxxxxxxxxx",
                                          role=Role.objects.get(name="Owner"))
    prod = Product.objects.create(sku_code="SKU-1", title="HP 250 G9",
                                  category=cat, default_supplier=sup)
    camp = Campaign.objects.create(code="2044", product=prod, supplier=sup, category=cat,
                                   title="HP 250 G9", moq_target=100, committed_units=0,
                                   deadline=timezone.now() + timedelta(days=5),
                                   status=CampaignStatus.LIVE, landed_cost_cny="1500.00",
                                   landed_cost_ghs="3000.00", created_by=owner)
    t1 = CampaignTier.objects.create(campaign=camp, label="S", sequence=1,
                                     unit_price_ghs=price, min_quantity=0, max_quantity=49)
    t2 = CampaignTier.objects.create(campaign=camp, label="M", sequence=2,
                                     unit_price_ghs="4250.00", min_quantity=50)
    units = 0
    for i in range(n_buyers):
        cust = Customer.objects.create_customer(phone=f"024000010{i}", full_name=f"Buyer{i}")
        Order.objects.create(code=f"ORD-{i}", customer=cust, campaign=camp, chosen_tier=t1,
                             quantity=qty, unit_price_locked=price,
                             total_amount=str(float(price) * qty), escrow_state="held")
        units += qty
    camp.committed_units = units
    camp.save(update_fields=["committed_units"])
    return owner, camp, cat, t1, t2


def _api(owner):
    c = APIClient()
    c.force_authenticate(owner)
    return c


# --- P1: item 1 - list aggregates -----------------------------------------
def test_list_aggregates():
    owner, camp, *_ = _world(3)
    rows = _api(owner).get(f"{C}/").data["results"]
    row = next(r for r in rows if r["code"] == "2044")
    assert row["participants_count"] == 3
    assert row["held_ghs"] == "27600.00"          # 3 buyers x 2 x 4600
    assert row["current_tier"]["sequence"] == 1   # 6 committed < 50 -> tier 1
    assert row["share_url"].endswith("/c/2044-hp-250-g9")


# --- P1: item 2 - per-campaign stats --------------------------------------
def test_stats():
    owner, camp, *_ = _world(3)
    r = _api(owner).get(f"{C}/{camp.id}/stats/")
    assert r.status_code == 200
    assert r.data["participants"] == 3
    assert r.data["held_ghs"] == "27600.00"
    assert r.data["avg_units_per_buyer"] == "2.00"
    assert len(r.data["daily_commitments"]) == 14
    t1_units = next(t["units"] for t in r.data["tiers"] if t["sequence"] == 1)
    assert t1_units == 6
    assert float(r.data["blended_margin_pct"]) > 0


# --- P1: item 3 - dashboard summary ---------------------------------------
def test_summary():
    owner, camp, *_ = _world(3)
    r = _api(owner).get(f"{C}/summary/")
    assert r.status_code == 200
    assert r.data["live"] >= 1
    assert r.data["funds_held_ghs"] == "27600.00"
    assert "refund_liability_ghs" in r.data


# --- P1: item 4 - multi-status filter + progress ordering ------------------
def test_status_in_and_progress_ordering():
    owner, camp, *_ = _world(3)
    r = _api(owner).get(f"{C}/?status__in=live,closing&ordering=progress")
    assert r.status_code == 200
    assert any(x["code"] == "2044" for x in r.data["results"])
    r2 = _api(owner).get(f"{C}/?status__in=failed,cancelled")
    assert all(x["status"] in ("failed", "cancelled") for x in r2.data["results"])


# --- P2: item 5 - nudge buyers (success, cooldown, idempotency) ------------
def test_nudge_success_and_cooldown():
    owner, camp, *_ = _world(3)
    NotificationChannelConfig.objects.update_or_create(
        channel="push", defaults={"is_active": True})
    api = _api(owner)
    r = api.post(f"{C}/{camp.id}/nudge/", {"channels": ["push"]}, format="json")
    assert r.status_code == 200 and r.data["queued"]["push"] == 3
    r2 = api.post(f"{C}/{camp.id}/nudge/", {"channels": ["push"]}, format="json")
    assert r2.status_code == 429           # cooldown


def test_nudge_idempotency_key():
    owner, camp, *_ = _world(2)
    NotificationChannelConfig.objects.update_or_create(
        channel="push", defaults={"is_active": True})
    api = _api(owner)
    r1 = api.post(f"{C}/{camp.id}/nudge/", {"channels": ["push"]}, format="json",
                  HTTP_IDEMPOTENCY_KEY="k1")
    r2 = api.post(f"{C}/{camp.id}/nudge/", {"channels": ["push"]}, format="json",
                  HTTP_IDEMPOTENCY_KEY="k1")
    assert r1.data["queued"]["push"] == 2
    assert r2.status_code == 200 and r2.data["queued"]["push"] == 0   # replay, deduped


# --- P2: item 6 - publish broadcast + audiences ---------------------------
def test_publish_with_broadcast():
    owner, camp, cat, *_ = _world(3)
    FxRate.objects.create(date=timezone.now().date(), cny_to_ghs="2.0000", buffer_pct="0")
    prod = Product.objects.create(sku_code="SKU-D", title="Draft Item",
                                  category=cat, default_supplier=camp.supplier)
    draft = Campaign.objects.create(code="2099", product=prod, supplier=camp.supplier,
                                    category=cat, title="Draft", moq_target=50,
                                    deadline=timezone.now() + timedelta(days=10),
                                    status=CampaignStatus.DRAFT, landed_cost_cny="1000.00",
                                    created_by=owner)
    CampaignTier.objects.create(campaign=draft, label="S", sequence=1,
                                unit_price_ghs="3000.00", min_quantity=0)
    r = _api(owner).post(f"{C}/{draft.id}/publish/",
                         {"notify": {"push": True, "sms": False}}, format="json")
    assert r.status_code == 200
    assert r.data["status"] == "live"
    assert r.data["broadcast"]["push"] == 3          # category buyers reached
    assert r.data["broadcast"]["sms"] == 0


def test_audiences():
    owner, camp, cat, *_ = _world(3)
    r = _api(owner).get(f"/api/v1/notifications/audiences/?category={cat.id}")
    assert r.status_code == 200
    push = next(a for a in r.data if a["channel"] == "push")
    assert push["size"] == 3
    assert any(a["channel"] == "sms" and "unit_cost_ghs" in a for a in r.data)


# --- P2: item 7 - share_url shape (covered in list test) ------------------

# --- P3: item 8 + 10 - atomic create with nested tiers/images + supplier url
def test_atomic_create():
    owner, camp, cat, *_ = _world(0)
    prod = Product.objects.create(sku_code="SKU-N", title="New Rig",
                                  category=cat, default_supplier=camp.supplier)
    body = {
        "product": str(prod.id), "supplier": str(camp.supplier.id),
        "category": str(cat.id), "title": "New Rig Bulk", "moq_target": 40,
        "deadline": (timezone.now() + timedelta(days=14)).isoformat(),
        "landed_cost_cny": "900.00",
        "supplier_product_url": "https://detail.1688.com/offer/123.html",
        "tiers": [
            {"label": "Base", "sequence": 1, "unit_price_ghs": "2500.00", "min_quantity": 0},
            {"label": "Bulk", "sequence": 2, "unit_price_ghs": "2300.00", "min_quantity": 40},
        ],
        "image_urls": ["https://cdn.test/a.jpg", "https://cdn.test/b.jpg"],
    }
    r = _api(owner).post(f"{C}/", body, format="json")
    assert r.status_code == 201, r.data
    assert len(r.data["tiers"]) == 2
    assert len(r.data["images"]) == 2
    assert r.data["supplier_product_url"] == "https://detail.1688.com/offer/123.html"
    created = Campaign.objects.get(id=r.data["id"])
    assert created.tiers.count() == 2 and created.images.count() == 2


# --- P3: item 9 - campaign CSV export -------------------------------------
def test_export_campaigns_csv():
    owner, camp, *_ = _world(0)
    r = _api(owner).get("/api/v1/platform/export/campaigns/")
    assert r.status_code == 200
    assert r["Content-Type"].startswith("text/csv")
    assert "2044" in r.content.decode()


# --- P3: item 11 - flier PNG ----------------------------------------------
def test_flier_png():
    owner, camp, *_ = _world(3)
    r = _api(owner).get(f"{C}/{camp.id}/flier/")
    assert r.status_code == 200
    assert r["Content-Type"] == "image/png"
    assert r.content[:8] == b"\x89PNG\r\n\x1a\n"


# --- follow-ups -----------------------------------------------------------
def test_stats_window_shows_history_for_fresh_campaign():
    # deadline 5d out -> window ends at min(deadline, today+6)=deadline, starts 13d
    # earlier, so today's commitments are inside the window (not an all-forecast chart).
    owner, camp, *_ = _world(3)
    r = _api(owner).get(f"{C}/{camp.id}/stats/")
    assert sum(d["units"] for d in r.data["daily_commitments"]) == 6
    assert max(d["units"] for d in r.data["daily_commitments"]) == 6   # all placed today


def test_summary_money_is_finance_gated():
    owner, camp, *_ = _world(3)
    ops = StaffUser.objects.create_user(email="ops@e.test", full_name="Ops",
                                        password="pw-xxxxxxxxxx",
                                        role=Role.objects.get(name="Ops manager"))
    r_owner = _api(owner).get(f"{C}/summary/")
    r_ops = _api(ops).get(f"{C}/summary/")
    assert r_owner.data["funds_held_ghs"] == "27600.00"        # has ledger_finance:view
    assert r_ops.data["funds_held_ghs"] is None                # campaigns:view only
    assert r_ops.data["refund_liability_ghs"] is None
    assert r_ops.data["live"] == r_owner.data["live"]          # counts still visible


def test_export_accepts_comma_separated_status():
    owner, camp, *_ = _world(0)
    r = _api(owner).get("/api/v1/platform/export/campaigns/?status=live,closing")
    assert r.status_code == 200
    assert "2044" in r.content.decode()
    r2 = _api(owner).get("/api/v1/platform/export/campaigns/?status=failed,cancelled")
    assert "2044" not in r2.content.decode()


def test_shop_lookup_by_code():
    owner, camp, *_ = _world(0)
    api = APIClient()                                          # public, no auth
    r = api.get(f"/api/v1/shop/campaigns/by-code/{camp.code}/")
    assert r.status_code == 200 and r.data["code"] == "2044"
    assert api.get("/api/v1/shop/campaigns/by-code/nope/").status_code == 404
    camp.status = CampaignStatus.DRAFT
    camp.save(update_fields=["status"])
    assert api.get(f"/api/v1/shop/campaigns/by-code/{camp.code}/").status_code == 404
