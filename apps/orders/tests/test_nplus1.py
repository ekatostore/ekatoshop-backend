"""
No-N+1 regression guards: each list endpoint must issue a CONSTANT number of
queries regardless of how many rows it returns. We measure at two row counts
and assert the query count doesn't grow.
"""
from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.accounts.models import Customer, StaffUser
from apps.campaigns import services as csvc
from apps.campaigns.models import Campaign, CampaignTier, FxRate
from apps.catalog.models import Category, DutyClass, Product, Supplier
from apps.fulfillment import services as fsvc
from apps.orders import services as osvc

pytestmark = pytest.mark.django_db


@pytest.fixture
def superuser(db):
    return StaffUser.objects.create_superuser(email="root@e.test", full_name="R",
                                              password="pw-xxxxxxxxxx")


def _catalog():
    FxRate.objects.get_or_create(date=timezone.now().date(), defaults={"cny_to_ghs": "1.86"})
    duty, _ = DutyClass.objects.get_or_create(name="IT", defaults={"duty_rate": 5})
    cat, _ = Category.objects.get_or_create(name="Laptops", parent=None,
                                            defaults={"duty_class": duty})
    sup, _ = Supplier.objects.get_or_create(company_name="Vinsic",
                                            defaults={"min_order_qty": 1, "lead_time_max": 20})
    return cat, sup


def _campaign(owner, code, moq=1000):
    cat, sup = _catalog()
    prod = Product.objects.create(sku_code=f"SKU-{code}", title=f"P{code}",
                                  category=cat, default_supplier=sup)
    c = Campaign.objects.create(code=code, product=prod, supplier=sup, category=cat,
                                title=f"C{code}", moq_target=moq,
                                deadline=timezone.now() + timedelta(days=14),
                                landed_cost_cny="3410.00", created_by=owner)
    CampaignTier.objects.create(campaign=c, label="S", sequence=1, unit_price_ghs="4250.00")
    csvc.publish(c, owner)
    return c


def _paid_order(campaign, phone):
    cust = Customer.objects.create_customer(phone=phone, full_name="B")
    order, pay = osvc.checkout(customer=cust, campaign_id=campaign.id,
                               tier_id=campaign.tiers.first().id, quantity=1)
    osvc.confirm_payment(pay.id)
    return order


def _qcount(api, url):
    with CaptureQueriesContext(connection) as ctx:
        r = api.get(url)
    assert r.status_code == 200
    return len(ctx.captured_queries)


def test_admin_orders_list_is_constant_queries(api, superuser):
    api.force_authenticate(user=superuser)
    c = _campaign(superuser, "NQ1")
    for i in range(2):
        _paid_order(c, f"024551000{i}")
    q_small = _qcount(api, "/api/v1/orders/")
    for i in range(2, 6):
        _paid_order(c, f"024551000{i}")
    q_large = _qcount(api, "/api/v1/orders/")
    assert q_large == q_small, f"N+1 in orders list: {q_small} -> {q_large}"


def test_admin_campaigns_list_is_constant_queries(api, superuser):
    api.force_authenticate(user=superuser)
    _campaign(superuser, "NQC1")
    _campaign(superuser, "NQC2")
    q_small = _qcount(api, "/api/v1/campaigns/campaigns/")
    for code in ("NQC3", "NQC4", "NQC5"):
        _campaign(superuser, code)
    q_large = _qcount(api, "/api/v1/campaigns/campaigns/")
    assert q_large == q_small, f"N+1 in campaigns list: {q_small} -> {q_large}"


def test_purchase_order_list_is_constant_queries(api, superuser):
    api.force_authenticate(user=superuser)
    for i, code in enumerate(("NQP1", "NQP2")):
        c = _campaign(superuser, code, moq=1)
        _paid_order(c, f"0245{i:06d}")
        c.refresh_from_db()
        fsvc.release_and_issue_po(c.id, superuser)
    q_small = _qcount(api, "/api/v1/fulfillment/purchase-orders/")
    for i, code in enumerate(("NQP3", "NQP4", "NQP5"), start=10):
        c = _campaign(superuser, code, moq=1)
        _paid_order(c, f"0245{i:06d}")
        c.refresh_from_db()
        fsvc.release_and_issue_po(c.id, superuser)
    q_large = _qcount(api, "/api/v1/fulfillment/purchase-orders/")
    assert q_large == q_small, f"N+1 in PO list: {q_small} -> {q_large}"
