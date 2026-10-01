from decimal import Decimal

import pytest

from apps.campaigns.enums import CampaignStatus
from apps.campaigns.models import Campaign
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.orders import services
from apps.orders.enums import EscrowState, PaymentStatus

pytestmark = pytest.mark.django_db


def _order(customer, campaign, tier, qty=1):
    return services.checkout(customer=customer, campaign_id=campaign.id,
                             tier_id=tier.id, quantity=qty)


def test_checkout_snapshots_price_and_creates_pending(customer, live_campaign, tier):
    order, payment = _order(customer, live_campaign, tier, qty=2)
    assert order.unit_price_locked == Decimal("4250.00")
    assert order.total_amount == Decimal("8500.00")
    assert order.escrow_state == EscrowState.PENDING
    assert payment.status == PaymentStatus.PENDING
    assert live_campaign.committed_units == 0        # unpaid -> not counted yet


def test_confirm_posts_escrow_and_counts(customer, live_campaign, tier):
    order, payment = _order(customer, live_campaign, tier, qty=2)
    services.confirm_payment(payment.id)
    order.refresh_from_db()
    live_campaign.refresh_from_db()
    assert order.escrow_state == EscrowState.HELD
    assert live_campaign.committed_units == 2
    assert live_campaign.tiers_locked is True
    assert ledger.balance(chart.CASH_PAYSTACK) == Decimal("8500.00")
    assert ledger.balance(chart.CUSTOMER_ESCROW, customer_id=customer.id) == Decimal("8500.00")


def test_confirm_is_idempotent(customer, live_campaign, tier):
    order, payment = _order(customer, live_campaign, tier, qty=2)
    services.confirm_payment(payment.id)
    _, already = services.confirm_payment(payment.id)   # replay
    assert already is True
    live_campaign.refresh_from_db()
    assert live_campaign.committed_units == 2                      # not doubled
    assert ledger.balance(chart.CASH_PAYSTACK) == Decimal("8500.00")   # not doubled


def test_moq_crossing_transitions_to_target_met(customer, live_campaign, tier):
    # moq_target = 5
    o1, p1 = _order(customer, live_campaign, tier, qty=3)
    services.confirm_payment(p1.id)
    live_campaign.refresh_from_db()
    assert live_campaign.status == CampaignStatus.LIVE       # 3 < 5
    from apps.accounts.models import Customer
    c2 = Customer.objects.create_customer(phone="0205551120", full_name="Kofi")
    o2, p2 = _order(c2, live_campaign, tier, qty=2)
    services.confirm_payment(p2.id)
    live_campaign.refresh_from_db()
    assert live_campaign.committed_units == 5
    assert live_campaign.status == CampaignStatus.TARGET_MET


def test_cannot_join_draft_campaign(customer, live_campaign, tier):
    from rest_framework.exceptions import ValidationError
    draft = Campaign.objects.create(
        code="2099", product=live_campaign.product, supplier=live_campaign.supplier,
        category=live_campaign.category, title="Draft", moq_target=10,
        deadline=live_campaign.deadline, created_by=live_campaign.created_by)
    with pytest.raises(ValidationError):
        services.checkout(customer=customer, campaign_id=draft.id,
                          tier_id=tier.id, quantity=1)


def test_per_buyer_cap_enforced(customer, live_campaign, tier):
    from rest_framework.exceptions import ValidationError
    Campaign.objects.filter(id=live_campaign.id).update(per_buyer_cap=2)
    with pytest.raises(ValidationError):
        services.checkout(customer=customer, campaign_id=live_campaign.id,
                          tier_id=tier.id, quantity=3)
