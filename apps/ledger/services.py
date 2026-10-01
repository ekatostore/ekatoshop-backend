"""
The posting service - the only writer of the ledger.

post() is atomic and enforces the double-entry invariant (Sum debits ==
Sum credits, >0, single currency, >=2 legs). Entry numbers are gapless via a
locked counter. Corrections are made with reverse(), never by editing rows
(the DB triggers forbid that anyway). Balances are derived from the lines.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from apps.common.money import to_money

from .enums import JournalSource, NormalBalance
from .models import JournalEntry, JournalLine, LedgerAccount, LedgerCounter

_ENTRY_COUNTER = "journal_entry_no"


@dataclass
class Leg:
    account: str            # account code
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    currency: str = "GHS"
    dims: dict = field(default_factory=dict)


def debit(account, amount, currency="GHS", **dims):
    return Leg(account=account, debit=to_money(amount), currency=currency, dims=dims)


def credit(account, amount, currency="GHS", **dims):
    return Leg(account=account, credit=to_money(amount), currency=currency, dims=dims)


_ALLOWED_DIMS = {"customer_id", "order_id", "po_id", "refund_id", "supplier_id"}


def _account_map(codes):
    accounts = {a.code: a for a in LedgerAccount.objects.filter(code__in=codes)}
    missing = set(codes) - set(accounts)
    if missing:
        raise ValidationError({"account": f"Unknown ledger account(s): {sorted(missing)}"})
    inactive = [c for c, a in accounts.items() if not a.is_active]
    if inactive:
        raise ValidationError({"account": f"Inactive ledger account(s): {inactive}"})
    return accounts


@transaction.atomic
def post(*, source_type, legs, description="", actor=None, source_id=None, posted_at=None):
    """Post a balanced journal entry. Returns the JournalEntry."""
    if len(legs) < 2:
        raise ValidationError({"legs": "A journal entry needs at least two legs."})

    currencies = {leg.currency for leg in legs}
    if len(currencies) != 1:
        raise ValidationError({"legs": "All legs of an entry must share one currency."})

    total_debit = sum((leg.debit for leg in legs), Decimal("0"))
    total_credit = sum((leg.credit for leg in legs), Decimal("0"))
    if total_debit <= 0:
        raise ValidationError({"legs": "Entry total must be positive."})
    if to_money(total_debit) != to_money(total_credit):
        raise ValidationError(
            {"legs": f"Unbalanced entry: debits {total_debit} != credits {total_credit}."})

    for leg in legs:
        bad = set(leg.dims) - _ALLOWED_DIMS
        if bad:
            raise ValidationError({"dims": f"Unknown dimension(s): {sorted(bad)}"})

    accounts = _account_map([leg.account for leg in legs])

    counter = LedgerCounter.objects.select_for_update().get(name=_ENTRY_COUNTER)
    counter.value += 1
    counter.save(update_fields=["value"])

    entry = JournalEntry.objects.create(
        entry_no=counter.value, source_type=source_type, source_id=source_id,
        actor=actor, description=description,
        **({"posted_at": posted_at} if posted_at else {}))

    JournalLine.objects.bulk_create([
        JournalLine(
            journal_entry=entry, posted_at=entry.posted_at,
            account=accounts[leg.account], debit_amount=leg.debit,
            credit_amount=leg.credit, currency=leg.currency, **leg.dims)
        for leg in legs
    ])
    return entry


@transaction.atomic
def reverse(entry, actor=None, description=""):
    """Post the mirror of an entry (swap debit/credit). Never edits the original."""
    legs = []
    for line in entry.lines.all():
        leg = Leg(account=line.account.code, currency=line.currency,
                  dims={k: getattr(line, k) for k in _ALLOWED_DIMS if getattr(line, k)})
        # swap sides
        leg.debit, leg.credit = line.credit_amount, line.debit_amount
        legs.append(leg)
    return post(
        source_type=JournalSource.REVERSAL, legs=legs, actor=actor,
        description=description or f"Reversal of JE#{entry.entry_no}",
        source_id=entry.id)


def balance(account_code, **dims):
    """Natural-sign balance for an account (positive on its normal side)."""
    account = LedgerAccount.objects.get(code=account_code)
    qs = JournalLine.objects.filter(account=account)
    for k, v in dims.items():
        if k not in _ALLOWED_DIMS:
            raise ValidationError({"dims": f"Unknown dimension: {k}"})
        qs = qs.filter(**{k: v})
    agg = qs.aggregate(d=Sum("debit_amount"), c=Sum("credit_amount"))
    d = agg["d"] or Decimal("0")
    c = agg["c"] or Decimal("0")
    net_debit = d - c
    return net_debit if account.normal_balance == NormalBalance.DEBIT else -net_debit


def balance_rows(as_of=None):
    """Per-account debit/credit totals and natural-sign balance, optionally as-of a time."""
    lines = JournalLine.objects.all()
    if as_of:
        lines = lines.filter(posted_at__lte=as_of)
    agg = {r['account']: r for r in
           lines.values('account').annotate(d=Sum('debit_amount'), c=Sum('credit_amount'))}
    rows = []
    for a in LedgerAccount.objects.filter(is_active=True).order_by('code'):
        g = agg.get(a.id, {})
        d = g.get('d') or Decimal('0')
        c = g.get('c') or Decimal('0')
        bal = (d - c) if a.normal_balance == NormalBalance.DEBIT else (c - d)
        rows.append({'code': a.code, 'name': a.name, 'type': a.type,
                     'currency': a.currency, 'debit_total': d, 'credit_total': c,
                     'balance': bal})
    return rows
