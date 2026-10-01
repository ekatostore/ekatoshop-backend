from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.accounts.models import Customer
from apps.campaigns import services as csvc
from apps.campaigns.enums import CampaignStatus
from apps.campaigns.models import Campaign, CampaignTier, FxRate
from apps.catalog.models import Category, DutyClass, Product, Supplier
from apps.fulfillment import services as fsvc
from apps.orders import services as osvc
from apps.orders.enums import EscrowState, OrderStatus

pytestmark = pytest.mark.django_db


def _short_campaign(owner):
    FxRate.objects.create(date=timezone.now().date(), cny_to_ghs="1.86")
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    cat = Category.objects.create(name="Laptops", duty_class=duty)
    sup = Supplier.objects.create(company_name="Vinsic", min_order_qty=100, lead_time_max=20)
    prod = Product.objects.create(sku_code="LP-1", title="HP", category=cat,
                                  default_supplier=sup)
    c = Campaign.objects.create(code="BM01", product=prod, supplier=sup, category=cat,
                                title="HP", moq_target=100,
                                deadline=timezone.now() + timedelta(days=14),
                                landed_cost_cny="3410.00", created_by=owner)
    CampaignTier.objects.create(campaign=c, label="S", sequence=1, unit_price_ghs="4250.00")
    csvc.publish(c, owner)
    cust = Customer.objects.create_customer(phone="0245517788", full_name="A")
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id,
                               tier_id=c.tiers.first().id, quantity=80)  # 80 < MOQ 100
    osvc.confirm_payment(pay.id)
    c.refresh_from_db()
    order.refresh_from_db()
    return c, order


def test_below_moq_blocked_without_override(owner):
    c, order = _short_campaign(owner)
    assert c.status == CampaignStatus.LIVE            # 80 < 100, not target_met
    with pytest.raises(ValidationError):
        fsvc.release_and_issue_po(c.id, owner)        # no override -> refused


def test_admin_can_proceed_below_moq(owner):
    c, order = _short_campaign(owner)
    po = fsvc.release_and_issue_po(c.id, owner, allow_below_moq=True)
    assert po.units == 80
    c.refresh_from_db()
    order.refresh_from_db()
    assert c.status == CampaignStatus.TARGET_MET
    assert order.status == OrderStatus.ORDERED
    assert order.escrow_state == EscrowState.RELEASED
    # audit records the deliberate below-MOQ override
    from apps.platform.models import AuditLog
    a = AuditLog.objects.get(action="release_and_issue_po", target_ref=c.code)
    assert a.metadata["below_moq"] is True
