"""Storefront browse: category endpoint, category_id on the feed, sort whitelist."""
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser
from apps.campaigns.enums import CampaignStatus
from apps.campaigns.models import Campaign, CampaignTier
from apps.catalog.models import Category, DutyClass, Product, Supplier

pytestmark = pytest.mark.django_db


def _setup():
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    cat_a = Category.objects.create(name="Laptops", duty_class=duty, sort_order=1)
    cat_b = Category.objects.create(name="Phones", duty_class=duty, sort_order=2)
    cat_empty = Category.objects.create(name="Empty", duty_class=duty, sort_order=3)
    sup = Supplier.objects.create(company_name="Vinsic", min_order_qty=100)
    owner = StaffUser.objects.create_user(email="o@e.test", full_name="O",
                                          password="pw-xxxxxxxxxx",
                                          role=Role.objects.get(name="Owner"))

    def mk(code, cat, committed, days):
        p = Product.objects.create(sku_code=f"SKU-{code}", title=f"P{code}",
                                   category=cat, default_supplier=sup)
        c = Campaign.objects.create(code=code, product=p, supplier=sup, category=cat,
                                    title=f"C{code}", moq_target=100,
                                    committed_units=committed,
                                    deadline=timezone.now() + timedelta(days=days),
                                    status=CampaignStatus.LIVE,
                                    landed_cost_cny="3410.00", created_by=owner)
        CampaignTier.objects.create(campaign=c, label="S", sequence=1,
                                    unit_price_ghs="4250.00")
        return c

    mk("3001", cat_a, 80, 5)
    mk("3002", cat_a, 20, 20)
    mk("3003", cat_b, 50, 10)
    return cat_a, cat_b, cat_empty


def _results(resp):
    return resp.data["results"] if isinstance(resp.data, dict) else resp.data


def test_categories_endpoint_lists_only_used_with_counts():
    cat_a, cat_b, cat_empty = _setup()
    r = APIClient().get("/api/v1/shop/categories/")
    assert r.status_code == 200
    by_id = {c["id"]: c for c in r.data}
    assert str(cat_a.id) in by_id and str(cat_b.id) in by_id
    assert str(cat_empty.id) not in by_id          # no live campaigns -> excluded
    assert by_id[str(cat_a.id)]["campaign_count"] == 2
    assert by_id[str(cat_b.id)]["campaign_count"] == 1


def test_feed_exposes_category_id_and_filters():
    cat_a, _, _ = _setup()
    api = APIClient()
    assert all("category_id" in i for i in _results(api.get("/api/v1/shop/campaigns/")))
    r = api.get(f"/api/v1/shop/campaigns/?category={cat_a.id}")
    assert {i["category_id"] for i in _results(r)} == {str(cat_a.id)}


def test_ordering_whitelist_accepted_and_sorts():
    _setup()
    api = APIClient()
    for o in ("deadline", "-deadline", "committed_units", "-committed_units",
              "created_at", "-created_at"):
        assert api.get(f"/api/v1/shop/campaigns/?ordering={o}").status_code == 200
    vals = [i["committed_units"] for i in
            _results(api.get("/api/v1/shop/campaigns/?ordering=committed_units"))]
    assert vals == sorted(vals)
