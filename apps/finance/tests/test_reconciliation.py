from datetime import date
from decimal import Decimal

import pytest
from django.utils import timezone

from apps.accounts.models import Customer
from apps.finance import services
from apps.finance.enums import ReconResult
from apps.finance.models import FeePosting
from apps.ledger import chart
from apps.ledger import services as ledger
from apps.orders import services as osvc

pytestmark = pytest.mark.django_db


def test_fee_posting_is_idempotent_and_hits_ledger(held_order, owner):
    campaign, order, cust = held_order
    # a second order confirmed WITH a Paystack fee
    c2 = Customer.objects.create_customer(phone="0205551120", full_name="Kofi")
    o2, p2 = osvc.checkout(customer=c2, campaign_id=campaign.id,
                           tier_id=campaign.tiers.first().id, quantity=1)
    osvc.confirm_payment(p2.id, gateway_fee=Decimal("130.00"))

    posted, total = services.post_collection_fees(actor=owner)
    assert posted == 1 and total == Decimal("130.00")
    assert ledger.balance(chart.PROCESSING_FEES) == Decimal("130.00")
    # Cash-Paystack reduced by the fee for that order
    assert ledger.balance(chart.CASH_PAYSTACK, order_id=o2.id) == Decimal("4120.00")  # 4250-130

    # idempotent: running again posts nothing
    posted2, _ = services.post_collection_fees(actor=owner)
    assert posted2 == 0
    assert FeePosting.objects.count() == 1


def test_reconcile_classifies_all_cases(held_order, owner):
    campaign, order, cust = held_order
    payment = order.payments.get()          # succeeded, from checkout+confirm
    refund = services.cancel_order(order, cust)
    services.process_refund(refund.id, owner)
    refund.refresh_from_db()
    transfer = refund.transfer

    lines = [
        {"reference": payment.paystack_reference, "amount": "8500.00"},  # matched
        {"reference": transfer.reference, "amount": "9000.00"},          # amount_mismatch
        {"reference": "PAY_UNKNOWN", "amount": "50.00"},                 # provider_only
    ]
    # A sweep recorded today that the statement doesn't show -> missing_at_provider.
    # (Only our records dated the statement day are checked.)
    services.owner_sweep(Decimal("100.00"), owner, fee=Decimal("0"))
    run = services.reconcile(statement_lines=lines, statement_date=timezone.localdate(),
                             actor=owner)
    results = {ln.result for ln in run.lines.all()}
    assert ReconResult.MATCHED in results
    assert ReconResult.AMOUNT_MISMATCH in results
    assert ReconResult.PROVIDER_ONLY in results
    assert ReconResult.MISSING_AT_PROVIDER in results
    assert run.matched == 1


def test_settlement_record_is_idempotent(owner):
    from django.utils import timezone
    a = services.record_settlement(paystack_settlement_id="SET_1", amount="10000",
                                   fees_deducted="150", settled_at=timezone.now(), actor=owner)
    b = services.record_settlement(paystack_settlement_id="SET_1", amount="10000",
                                   fees_deducted="150", settled_at=timezone.now(), actor=owner)
    assert a.id == b.id
