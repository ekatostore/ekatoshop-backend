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


@pytest.fixture
def target_met_campaign(db, owner):
    """A campaign at MOQ with one held, paid order (ready for the saga)."""
    FxRate.objects.create(date=timezone.now().date(), cny_to_ghs="1.8600")
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    cat = Category.objects.create(name="Laptops", duty_class=duty)
    sup = Supplier.objects.create(company_name="Vinsic", min_order_qty=100,
                                  incoterm="FOB Shenzhen", lead_time_max=25)
    prod = Product.objects.create(sku_code="LP-0042", title="HP 250 G9",
                                  category=cat, default_supplier=sup)
    c = Campaign.objects.create(
        code="2001", product=prod, supplier=sup, category=cat, title="HP group buy",
        moq_target=5, deadline=timezone.now() + timedelta(days=14),
        landed_cost_cny="3410.00", created_by=owner)
    CampaignTier.objects.create(campaign=c, label="Single", sequence=1, unit_price_ghs="4250.00")
    campaign_services.publish(c, owner)

    cust = Customer.objects.create_customer(phone="0245517788", full_name="Ama")
    order, payment = order_services.checkout(customer=cust, campaign_id=c.id,
                                             tier_id=c.tiers.first().id, quantity=5)
    order_services.confirm_payment(payment.id)
    c.refresh_from_db()
    return c, order


@pytest.fixture
def issued_factory(db, owner):
    """Build a fully-issued campaign: published -> paid to MOQ -> release+PO.
    Returns (campaign, po, order) with the order in 'ordered' status."""
    from apps.fulfillment import services as f_services

    def _make(code, phone, moq=3, qty=3):
        FxRate.objects.get_or_create(date=timezone.now().date(),
                                     defaults={"cny_to_ghs": "1.8600"})
        duty, _ = DutyClass.objects.get_or_create(name="IT", defaults={"duty_rate": 5})
        cat, _ = Category.objects.get_or_create(name="Laptops", parent=None,
                                                defaults={"duty_class": duty})
        sup, _ = Supplier.objects.get_or_create(
            company_name="Vinsic",
            defaults={"min_order_qty": 100, "lead_time_max": 25, "incoterm": "FOB SZ"})
        prod = Product.objects.create(sku_code=f"SKU-{code}", title=f"P{code}",
                                      category=cat, default_supplier=sup)
        c = Campaign.objects.create(
            code=code, product=prod, supplier=sup, category=cat, title=f"C{code}",
            moq_target=moq, deadline=timezone.now() + timedelta(days=14),
            landed_cost_cny="3410.00", created_by=owner)
        tier = CampaignTier.objects.create(campaign=c, label="S", sequence=1,
                                           unit_price_ghs="4250.00")
        campaign_services.publish(c, owner)
        cust = Customer.objects.create_customer(phone=phone, full_name="B")
        order, pay = order_services.checkout(customer=cust, campaign_id=c.id,
                                             tier_id=tier.id, quantity=qty)
        order_services.confirm_payment(pay.id)
        c.refresh_from_db()
        po = f_services.release_and_issue_po(c.id, owner)
        order.refresh_from_db()
        return c, po, order
    return _make


@pytest.fixture
def issued(issued_factory):
    return issued_factory("3001", "0245517788")
