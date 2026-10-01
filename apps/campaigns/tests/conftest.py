from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Role, StaffUser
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
def owner(staff_factory):
    return staff_factory("owner@e.test", "Owner")


@pytest.fixture
def fx(db):
    return FxRate.objects.create(date=timezone.now().date(), cny_to_ghs="1.8600")


@pytest.fixture
def product(db):
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    cat = Category.objects.create(name="Laptops", duty_class=duty)
    sup = Supplier.objects.create(company_name="Vinsic", min_order_qty=100)
    return Product.objects.create(sku_code="LP-0042", title="HP 250 G9",
                                  category=cat, default_supplier=sup)


@pytest.fixture
def draft_campaign(product, owner):
    c = Campaign.objects.create(
        code="2001", product=product, supplier=product.default_supplier,
        category=product.category, title="HP 250 G9 group buy", moq_target=100,
        deadline=timezone.now() + timedelta(days=14),
        landed_cost_cny="3410.00", created_by=owner)
    CampaignTier.objects.create(campaign=c, label="Single", sequence=1, unit_price_ghs="4250.00")
    return c
