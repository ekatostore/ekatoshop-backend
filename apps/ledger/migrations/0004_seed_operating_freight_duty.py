# Hand-written for the finance/ops gaps change (2026-09-27); mirrors makemigrations output.
"""Seed the operating cash, accrued freight & duty, and freight/duty expense accounts."""
from django.db import migrations

ACCOUNTS = [
    ("1020", "Cash — Operating", "asset", "debit", False),
    ("2400", "Accrued freight & duty", "liability", "credit", True),
    ("5010", "Freight & logistics", "expense", "debit", False),
    ("5020", "Import duty & clearing", "expense", "debit", False),
]


def seed(apps, schema_editor):
    Account = apps.get_model("ledger", "LedgerAccount")
    for code, name, atype, nb, control in ACCOUNTS:
        Account.objects.get_or_create(code=code, defaults={
            "name": name, "type": atype, "normal_balance": nb, "is_control": control})


def unseed(apps, schema_editor):
    apps.get_model("ledger", "LedgerAccount").objects.filter(
        code__in=[a[0] for a in ACCOUNTS], lines__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('ledger', '0003_append_only_triggers'),
    ]

    operations = [migrations.RunPython(seed, unseed)]
