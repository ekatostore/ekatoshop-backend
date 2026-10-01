from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import Customer, Role, StaffUser
from apps.campaigns import services as campaign_services
from apps.campaigns.models import Campaign, CampaignTier, FxRate
from apps.catalog.models import Category, DutyClass, Product, Supplier
from apps.orders import services as order_services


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


def _campaign(owner, code, moq):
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
    campaign_services.publish(c, owner)
    return c


@pytest.fixture
def held_order(db, owner):
    """A paid, held order on a campaign still short of MOQ (so it's cancellable)."""
    c = _campaign(owner, "5001", moq=10)
    cust = Customer.objects.create_customer(phone="0245517788", full_name="Ama",
                                            momo_payout_number="0245517788")
    order, pay = order_services.checkout(customer=cust, campaign_id=c.id,
                                         tier_id=c.tiers.first().id, quantity=2)
    order_services.confirm_payment(pay.id)
    order.refresh_from_db()
    return c, order, cust
