from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Customer, Role, StaffUser
from apps.campaigns import services as csvc
from apps.campaigns.models import Campaign, CampaignTier, FxRate
from apps.catalog.models import Category, DutyClass, Product, Supplier
from apps.orders import services as osvc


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


@pytest.fixture(autouse=True)
def _mock_transfers(monkeypatch):
    monkeypatch.setattr("apps.finance.paystack_transfers.create_transfer_recipient",
                        lambda **kw: "RCP_test")
    monkeypatch.setattr("apps.finance.paystack_transfers.initiate_transfer",
                        lambda **kw: {"transfer_code": "TRF_test", "status": "pending"})


@pytest.fixture
def campaign_factory(db, owner):
    def _make(code, moq):
        FxRate.objects.get_or_create(date=timezone.now().date(), defaults={"cny_to_ghs": "1.86"})
        duty, _ = DutyClass.objects.get_or_create(name="IT", defaults={"duty_rate": 5})
        cat, _ = Category.objects.get_or_create(name="Laptops", parent=None,
                                                defaults={"duty_class": duty})
        sup, _ = Supplier.objects.get_or_create(company_name="Vinsic",
                                                defaults={"min_order_qty": 100})
        prod = Product.objects.create(sku_code=f"SKU-{code}", title=f"P{code}",
                                      category=cat, default_supplier=sup)
        c = Campaign.objects.create(code=code, product=prod, supplier=sup, category=cat,
                                    title=f"C{code}", moq_target=moq,
                                    deadline=timezone.now() + timedelta(days=14),
                                    landed_cost_cny="3410.00", created_by=owner)
        CampaignTier.objects.create(campaign=c, label="S", sequence=1, unit_price_ghs="4250.00")
        csvc.publish(c, owner)
        return c
    return _make


@pytest.fixture
def customer_factory(db):
    def _make(phone, lang="en"):
        return Customer.objects.create_customer(phone=phone, full_name="B", language=lang)
    return _make


def paid_order(customer, campaign, qty=1):
    order, pay = osvc.checkout(customer=customer, campaign_id=campaign.id,
                               quantity=qty)          # server picks the band tier
    osvc.confirm_payment(pay.id)
    order.refresh_from_db()
    return order
