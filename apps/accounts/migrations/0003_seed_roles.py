"""Seed the five system roles and their default permission matrix.

Idempotent: safe to re-run. Area strings are hard-coded (migrations must not
import app enums, which can change). Matrix values: [view, create, edit, approve].
"""
from django.db import migrations

# area -> [view, create, edit, approve]
MATRIX = {
    "Owner": {
        "campaigns": [1, 1, 1, 1],
        "shipments": [1, 1, 1, 1],
        "orders_customers": [1, 1, 1, 1],
        "refunds_payouts": [1, 1, 1, 1],
        "ledger_finance": [1, 1, 1, 1],
        "messaging": [1, 1, 1, 1],
        "settings_admin": [1, 1, 1, 1],
    },
    "Finance": {
        "ledger_finance": [1, 1, 1, 1],
        "refunds_payouts": [1, 1, 1, 1],
        "orders_customers": [1, 0, 0, 0],
        "campaigns": [1, 0, 0, 0],
        "shipments": [1, 0, 0, 0],
        "messaging": [1, 0, 0, 0],
    },
    "Ops manager": {
        "campaigns": [1, 1, 1, 1],
        "shipments": [1, 1, 1, 1],
        "orders_customers": [1, 1, 1, 0],
        "messaging": [1, 1, 0, 0],
        "refunds_payouts": [1, 0, 0, 0],  # view only; hard guard blocks moves
    },
    "Support": {
        "orders_customers": [1, 0, 0, 0],
        "messaging": [1, 1, 0, 0],
        "campaigns": [1, 0, 0, 0],
        "shipments": [1, 0, 0, 0],
    },
    "Warehouse": {
        "shipments": [1, 0, 1, 0],  # advance stages
    },
}

DESCRIPTIONS = {
    "Owner": "Full access, including refunds and payouts.",
    "Finance": "Ledger, refunds and payouts.",
    "Ops manager": "Campaigns, purchase orders and shipments.",
    "Support": "Read orders; customer chat.",
    "Warehouse": "Advance shipment stages only.",
}


def seed(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    RolePermission = apps.get_model("accounts", "RolePermission")
    for role_name, areas in MATRIX.items():
        role, _ = Role.objects.get_or_create(
            name=role_name,
            defaults={"is_system": True, "description": DESCRIPTIONS[role_name]},
        )
        for area, (v, c, e, a) in areas.items():
            RolePermission.objects.update_or_create(
                role=role, area=area,
                defaults={"can_view": bool(v), "can_create": bool(c),
                          "can_edit": bool(e), "can_approve": bool(a)},
            )


def unseed(apps, schema_editor):
    Role = apps.get_model("accounts", "Role")
    Role.objects.filter(name__in=list(MATRIX), is_system=True).delete()


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_customer_role_staffuser_failed_login_count_and_more")]
    operations = [migrations.RunPython(seed, unseed)]
