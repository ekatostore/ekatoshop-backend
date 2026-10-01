"""Seed the chart of accounts + the journal-entry counter. Idempotent.

Rows are hard-coded (migrations must not import app code). apps/ledger/chart.py
holds the same data for application use; a test asserts they match.
"""
from django.db import migrations

# (code, name, type, normal_balance, is_control)
CHART = [
    ("1000", "Cash — Paystack balance", "asset", "debit", False),
    ("1010", "Cash — Holding (Stanbic)", "asset", "debit", False),
    ("1200", "Supplier prepayments", "asset", "debit", True),
    ("2000", "Customer escrow", "liability", "credit", True),
    ("2100", "Customer wallet", "liability", "credit", True),
    ("2200", "Refunds payable", "liability", "credit", True),
    ("2300", "VAT & levies payable", "liability", "credit", False),
    ("4000", "Sales revenue", "income", "credit", False),
    ("4100", "Delivery income", "income", "credit", False),
    ("5000", "Cost of goods sold", "expense", "debit", False),
    ("5100", "Referral / promo expense", "expense", "debit", False),
    ("5200", "Payment processing fees", "expense", "debit", False),
]


def seed(apps, schema_editor):
    Account = apps.get_model("ledger", "LedgerAccount")
    Counter = apps.get_model("ledger", "LedgerCounter")
    for code, name, atype, nb, control in CHART:
        Account.objects.update_or_create(
            code=code,
            defaults={"name": name, "type": atype, "normal_balance": nb,
                      "is_control": control, "currency": "GHS", "is_active": True})
    Counter.objects.get_or_create(name="journal_entry_no", defaults={"value": 0})


def unseed(apps, schema_editor):
    apps.get_model("ledger", "LedgerAccount").objects.filter(
        code__in=[c[0] for c in CHART]).delete()
    apps.get_model("ledger", "LedgerCounter").objects.filter(
        name="journal_entry_no").delete()


class Migration(migrations.Migration):
    dependencies = [("ledger", "0001_initial")]
    operations = [migrations.RunPython(seed, unseed)]
