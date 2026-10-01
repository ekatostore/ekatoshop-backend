from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Customer, Role, StaffUser
from apps.campaigns import services as campaign_services
from apps.campaigns.models import Campaign, CampaignTier, FxRate
from apps.catalog.models import Category, DutyClass, Product, Supplier


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def staff_factory(db):
    def _make(email, role):
        return StaffUser.objects.create_user(
            email=email, full_name="T", password="pw-xxxxxxxxxx",
            role=Role.objects.get(name=role))
    return _make


@pytest.fixture
def customer(db):
    return Customer.objects.create_customer(
        phone="0245517788", full_name="Ama", password="pw-xxxxxxxxxx")


@pytest.fixture
def owner(staff_factory):
    return staff_factory("owner@e.test", "Owner")


@pytest.fixture
def live_campaign(db, owner):
    FxRate.objects.create(date=timezone.now().date(), cny_to_ghs="1.8600")
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    cat = Category.objects.create(name="Laptops", duty_class=duty)
    sup = Supplier.objects.create(company_name="Vinsic", min_order_qty=100)
    prod = Product.objects.create(sku_code="LP-0042", title="HP 250 G9",
                                  category=cat, default_supplier=sup)
    c = Campaign.objects.create(
        code="2001", product=prod, supplier=sup, category=cat,
        title="HP group buy", moq_target=5,
        deadline=timezone.now() + timedelta(days=14),
        landed_cost_cny="3410.00", created_by=owner)
    CampaignTier.objects.create(campaign=c, label="Single", sequence=1, unit_price_ghs="4250.00")
    campaign_services.publish(c, owner)
    return c


@pytest.fixture
def tier(live_campaign):
    return live_campaign.tiers.first()


@pytest.fixture(autouse=True)
def _fake_paystack_init(monkeypatch):
    """Never hit the network in tests."""
    monkeypatch.setattr(
        "apps.orders.paystack.initialize_transaction",
        lambda **kw: {"access_code": "acc_test", "authorization_url": "https://pay/x",
                      "reference": kw["reference"]})
