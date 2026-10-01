from decimal import Decimal

import pytest

from apps.campaigns.enums import CampaignStatus
from apps.common.models import OutboxEvent
from apps.fulfillment import services
from apps.fulfillment.models import PurchaseOrder
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.orders.enums import EscrowState, OrderStatus

pytestmark = pytest.mark.django_db


def test_saga_releases_escrow_and_issues_po(target_met_campaign, owner):
    campaign, order = target_met_campaign
    assert campaign.status == CampaignStatus.TARGET_MET
    escrow_before = ledger.balance(chart.CUSTOMER_ESCROW, customer_id=order.customer_id)
    assert escrow_before == Decimal("21250.00")

    po = services.release_and_issue_po(campaign.id, owner)

    order.refresh_from_db()
    assert order.status == OrderStatus.ORDERED
    assert order.escrow_state == EscrowState.RELEASED
    # escrow liability for the buyer is now cleared
    assert ledger.balance(chart.CUSTOMER_ESCROW, customer_id=order.customer_id) == Decimal("0.00")
    # revenue + VAT recognised (sum == total)
    assert ledger.balance(chart.SALES_REVENUE) + ledger.balance(chart.VAT_PAYABLE) \
        == Decimal("21250.00")
    # PO issued for the full committed units
    assert po.units == 5 and po.campaign_id == campaign.id
    assert po.lines.count() == 1
    # broadcast queued via the outbox (not delivered inside the money txn)
    assert OutboxEvent.objects.filter(topic="campaign.moq_reached").count() == 1


def test_saga_is_idempotent(target_met_campaign, owner):
    from rest_framework.exceptions import ValidationError
    campaign, _ = target_met_campaign
    services.release_and_issue_po(campaign.id, owner)
    with pytest.raises(ValidationError):
        services.release_and_issue_po(campaign.id, owner)     # PO already issued
    assert PurchaseOrder.objects.filter(campaign=campaign).count() == 1


def test_saga_requires_target_met(db, owner):
    from datetime import timedelta

    from django.utils import timezone
    from rest_framework.exceptions import ValidationError

    from apps.campaigns.models import Campaign, CampaignTier, FxRate
    from apps.catalog.models import Category, DutyClass, Product, Supplier
    FxRate.objects.create(date=timezone.now().date(), cny_to_ghs="1.86")
    duty = DutyClass.objects.create(name="IT", duty_rate=5)
    cat = Category.objects.create(name="Laptops", duty_class=duty)
    sup = Supplier.objects.create(company_name="V", min_order_qty=10)
    prod = Product.objects.create(sku_code="X-1", title="X", category=cat)
    c = Campaign.objects.create(code="2050", product=prod, supplier=sup, category=cat,
                                title="Live", moq_target=10,
                                deadline=timezone.now() + timedelta(days=7),
                                landed_cost_cny="100", created_by=owner)
    CampaignTier.objects.create(campaign=c, label="S", sequence=1, unit_price_ghs="200")
    from apps.campaigns import services as cs
    cs.publish(c, owner)   # live, not target_met
    with pytest.raises(ValidationError):
        services.release_and_issue_po(c.id, owner)
