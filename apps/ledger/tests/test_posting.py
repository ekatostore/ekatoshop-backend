import uuid
from decimal import Decimal

import pytest
from django.db import Error, IntegrityError, transaction

from apps.ledger import chart, services
from apps.ledger.enums import JournalSource
from apps.ledger.models import JournalEntry, JournalLine, LedgerAccount

pytestmark = pytest.mark.django_db


def _pay(amount="8580", **dims):
    return services.post(
        source_type=JournalSource.PAYMENT,
        legs=[
            services.debit(chart.CASH_PAYSTACK, amount, **dims),
            services.credit(chart.CUSTOMER_ESCROW, amount, **dims),
        ],
        description="payment")


def test_balanced_post_creates_entry_and_lines():
    e = _pay()
    assert e.entry_no == 1
    assert e.lines.count() == 2
    assert JournalLine.objects.filter(journal_entry=e).count() == 2


def test_entry_numbers_are_gapless():
    a = _pay()
    b = _pay()
    assert (a.entry_no, b.entry_no) == (1, 2)


def test_unbalanced_entry_rejected():
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):
        services.post(source_type=JournalSource.PAYMENT, legs=[
            services.debit(chart.CASH_PAYSTACK, "100"),
            services.credit(chart.CUSTOMER_ESCROW, "90"),
        ])


def test_single_leg_rejected():
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):
        services.post(source_type=JournalSource.PAYMENT,
                      legs=[services.debit(chart.CASH_PAYSTACK, "100")])


def test_unknown_account_rejected():
    from rest_framework.exceptions import ValidationError
    with pytest.raises(ValidationError):
        services.post(source_type=JournalSource.PAYMENT, legs=[
            services.debit("9999", "10"), services.credit(chart.CASH_PAYSTACK, "10")])


def test_check_constraint_one_side_only():
    e = _pay()
    acct = LedgerAccount.objects.get(code=chart.CASH_PAYSTACK)
    with pytest.raises(IntegrityError), transaction.atomic():
        JournalLine.objects.create(
            journal_entry=e, posted_at=e.posted_at, account=acct,
            debit_amount=Decimal("5"), credit_amount=Decimal("5"))


def test_journal_lines_are_append_only():
    e = _pay()
    line = e.lines.first()
    with pytest.raises(Error), transaction.atomic():
        line.debit_amount = Decimal("1.00")
        line.save(update_fields=["debit_amount"])
    with pytest.raises(Error), transaction.atomic():
        JournalEntry.objects.filter(id=e.id).delete()


def test_reverse_nets_to_zero():
    cust = uuid.uuid4()
    e = _pay("8580", customer_id=cust)
    assert services.balance(chart.CASH_PAYSTACK) == Decimal("8580.00")
    assert services.balance(chart.CUSTOMER_ESCROW, customer_id=cust) == Decimal("8580.00")
    services.reverse(e)
    assert services.balance(chart.CASH_PAYSTACK) == Decimal("0.00")
    assert services.balance(chart.CUSTOMER_ESCROW, customer_id=cust) == Decimal("0.00")


def test_balance_is_dimension_scoped():
    c1, c2 = uuid.uuid4(), uuid.uuid4()
    _pay("100", customer_id=c1)
    _pay("250", customer_id=c2)
    assert services.balance(chart.CUSTOMER_ESCROW, customer_id=c1) == Decimal("100.00")
    assert services.balance(chart.CUSTOMER_ESCROW, customer_id=c2) == Decimal("250.00")
    assert services.balance(chart.CUSTOMER_ESCROW) == Decimal("350.00")  # control total
