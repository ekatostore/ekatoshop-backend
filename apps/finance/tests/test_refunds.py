from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from apps.campaigns.enums import CampaignStatus
from apps.finance import services
from apps.finance.enums import RefundResolution, RefundStatus
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.orders.enums import EscrowState, OrderStatus

pytestmark = pytest.mark.django_db


def test_cancel_queues_refund_and_moves_escrow(held_order):
    campaign, order, cust = held_order
    refund = services.cancel_order(order, cust, reason="changed_mind")
    order.refresh_from_db()
    assert order.status == OrderStatus.CANCELLED
    assert order.escrow_state == EscrowState.REFUNDED
    assert refund.status == RefundStatus.QUEUED
    # escrow -> refunds payable (liability still owed, not yet paid)
    assert ledger.balance(chart.CUSTOMER_ESCROW, customer_id=cust.id) == Decimal("0.00")
    assert ledger.balance(chart.REFUNDS_PAYABLE, refund_id=refund.id) == Decimal("8500.00")


def test_cannot_cancel_after_target_met(db, owner):
    from apps.accounts.models import Customer
    from apps.finance.tests.conftest import _campaign
    from apps.orders import services as osvc
    c = _campaign(owner, "5002", moq=2)
    cust = Customer.objects.create_customer(phone="0205551120", full_name="K")
    order, pay = osvc.checkout(customer=cust, campaign_id=c.id,
                               tier_id=c.tiers.first().id, quantity=2)
    osvc.confirm_payment(pay.id)          # meets MOQ -> target_met
    c.refresh_from_db()
    assert c.status == CampaignStatus.TARGET_MET
    from rest_framework.exceptions import ValidationError
    order.refresh_from_db()
    with pytest.raises(ValidationError):
        services.cancel_order(order, cust)


def test_process_then_complete_refund_pays_out(held_order, owner):
    campaign, order, cust = held_order
    refund = services.cancel_order(order, cust)
    services.process_refund(refund.id, owner)
    refund.refresh_from_db()
    assert refund.status == RefundStatus.PROCESSING
    assert refund.transfer and refund.attempts == 1
    # transfer.success webhook path
    services.complete_refund(refund.transfer.reference)
    refund.refresh_from_db()
    assert refund.status == RefundStatus.COMPLETED
    assert ledger.balance(chart.REFUNDS_PAYABLE, refund_id=refund.id) == Decimal("0.00")


def test_complete_refund_is_idempotent(held_order, owner):
    campaign, order, cust = held_order
    refund = services.cancel_order(order, cust)
    services.process_refund(refund.id, owner)
    refund.refresh_from_db()
    ref = refund.transfer.reference
    services.complete_refund(ref)
    services.complete_refund(ref)   # replay
    assert ledger.balance(chart.REFUNDS_PAYABLE, refund_id=refund.id) == Decimal("0.00")
    assert ledger.balance(chart.CASH_PAYSTACK, customer_id=cust.id) == Decimal("0.00")


def test_failed_refund_store_credit_goes_to_wallet(held_order, owner):
    campaign, order, cust = held_order
    refund = services.cancel_order(order, cust)
    services.process_refund(refund.id, owner)
    refund.refresh_from_db()
    services.fail_refund(refund.transfer.reference, reason="number not registered")
    refund.refresh_from_db()
    assert refund.status == RefundStatus.FAILED
    services.resolve_refund(refund.id, RefundResolution.STORE_CREDIT, owner)
    refund.refresh_from_db()
    cust.refresh_from_db()
    assert refund.status == RefundStatus.COMPLETED
    assert cust.wallet_balance == Decimal("8500.00")
    assert ledger.balance(chart.CUSTOMER_WALLET, customer_id=cust.id) == Decimal("8500.00")
    assert ledger.balance(chart.REFUNDS_PAYABLE, refund_id=refund.id) == Decimal("0.00")


def test_owner_sweep_moves_cash_to_holding(owner):
    # seed some Paystack cash first via a dummy balanced entry is unnecessary; just sweep
    services.owner_sweep("10000.00", owner, fee="8.00")
    assert ledger.balance(chart.CASH_HOLDING) == Decimal("10000.00")
    # cash-paystack reduced by amount + fee; processing fee expense recognised
    assert ledger.balance(chart.CASH_PAYSTACK) == Decimal("-10008.00")
    assert ledger.balance(chart.PROCESSING_FEES) == Decimal("8.00")


def test_working_day_sla_skips_weekends():
    # Fri 2026-09-18 + 5 working days. Sat/Sun skipped AND Mon 2026-09-21 is
    # Kwame Nkrumah Memorial Day (GH holiday), so it lands on Mon 2026-09-28.
    assert date(2026, 9, 21) in services._GH_HOLIDAYS
    start = datetime(2026, 9, 18, 10, 0, tzinfo=UTC)
    due = services.add_working_days(start, 5)
    assert due.weekday() < 5
    assert due.date() == date(2026, 9, 28)


def test_failed_campaign_refunds_all_holds(db, owner):
    from apps.finance.tests.conftest import _campaign
    campaign = _campaign(owner, "5003", moq=100)   # will never be met
    from apps.accounts.models import Customer
    from apps.orders import services as osvc
    for phone in ("0245510001", "0245510002"):
        cust = Customer.objects.create_customer(phone=phone, full_name="B")
        o, p = osvc.checkout(customer=cust, campaign_id=campaign.id,
                             tier_id=campaign.tiers.first().id, quantity=1)
        osvc.confirm_payment(p.id)
    refunds = services.refund_failed_campaign(campaign, actor=owner)
    campaign.refresh_from_db()
    assert campaign.status == CampaignStatus.FAILED
    assert len(refunds) == 2
