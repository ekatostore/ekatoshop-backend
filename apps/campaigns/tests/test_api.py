from datetime import timedelta

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db

ADMIN = "/api/v1/campaigns/campaigns/"
TIERS = "/api/v1/campaigns/tiers/"
FX = "/api/v1/campaigns/fx-rates/"
SHOP = "/api/v1/shop/campaigns/"


def _mk_payload(product):
    return {
        "product": str(product.id), "supplier": str(product.default_supplier_id),
        "category": str(product.category_id), "title": "New campaign",
        "moq_target": 100, "deadline": (timezone.now() + timedelta(days=10)).isoformat(),
        "landed_cost_cny": "3410.00",
    }


def test_ops_creates_campaign_with_code(api, staff_factory, product):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    r = api.post(ADMIN, _mk_payload(product), format="json")
    assert r.status_code == 201
    assert r.data["code"] and r.data["status"] == "draft"


def test_support_cannot_create_but_can_view(api, staff_factory, draft_campaign):
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.get(ADMIN).status_code == 200
    from apps.catalog.models import Product
    p = Product.objects.first()
    assert api.post(ADMIN, _mk_payload(p), format="json").status_code == 403


def test_publish_requires_approve(api, staff_factory, draft_campaign, fx):
    # Support has only view -> cannot publish
    api.force_authenticate(user=staff_factory("sup@e.test", "Support"))
    assert api.post(f"{ADMIN}{draft_campaign.id}/publish/").status_code == 403
    # Ops has approve -> can publish
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    r = api.post(f"{ADMIN}{draft_campaign.id}/publish/")
    assert r.status_code == 200 and r.data["status"] == "live"


def test_tier_frozen_after_publish(api, staff_factory, draft_campaign, fx):
    ops = staff_factory("ops@e.test", "Ops manager")
    api.force_authenticate(user=ops)
    api.post(f"{ADMIN}{draft_campaign.id}/publish/")
    r = api.post(TIERS, {"campaign": str(draft_campaign.id), "label": "Bulk",
                 "sequence": 2, "unit_price_ghs": "3950.00"}, format="json")
    assert r.status_code == 400


def test_extend_deadline_action(api, staff_factory, draft_campaign, fx):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    api.post(f"{ADMIN}{draft_campaign.id}/publish/")
    new = (draft_campaign.deadline + timedelta(days=3)).isoformat()
    r = api.post(f"{ADMIN}{draft_campaign.id}/extend-deadline/",
                 {"new_deadline": new}, format="json")
    assert r.status_code == 200 and r.data["extensions_used"] == 1


def test_fxrate_requires_settings_admin(api, staff_factory):
    api.force_authenticate(user=staff_factory("ops@e.test", "Ops manager"))
    payload = {"date": str(timezone.now().date()), "cny_to_ghs": "1.9000"}
    assert api.post(FX, payload, format="json").status_code == 403
    api.force_authenticate(user=staff_factory("owner@e.test", "Owner"))
    assert api.post(FX, payload, format="json").status_code == 201


def test_shop_is_public_and_hides_internals(api, draft_campaign, fx, owner):
    from apps.campaigns import services
    services.publish(draft_campaign, owner)          # make it visible
    r = api.get(SHOP)                                # no auth
    assert r.status_code == 200 and r.data["count"] == 1
    row = r.data["results"][0]
    for leaked in ("landed_cost_cny", "landed_cost_ghs", "supplier", "fx_rate",
                   "created_by"):
        assert leaked not in row
    assert "unit_price_ghs" in row["tiers"][0]       # tier price IS public


def test_shop_excludes_draft_and_cancelled(api, draft_campaign):
    # draft_campaign not published -> not visible
    assert api.get(SHOP).data["count"] == 0
