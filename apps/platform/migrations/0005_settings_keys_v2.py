# Hand-written for the settings v2 change (2026-09-27).
"""Rename stored setting keys to the v2 names and allow the `company` group.
Logic duplicated from apps/platform/defaults.upgrade_payload on purpose
(migrations must not import app code)."""
from django.db import migrations, models

GROUPS = [('campaign', 'Campaign defaults'), ('refund', 'Refund policy'),
          ('money', 'Money & FX'), ('tax', 'Tax & duty'), ('notifications', 'Notifications'),
          ('company', 'Company profile')]


def upgrade(group, p):
    p = dict(p or {})

    def move(old, new, conv=lambda v: v):
        if old in p:
            v = p.pop(old)
            p.setdefault(new, conv(v) if v is not None else v)
    if group == "campaign":
        move("extension_limit", "max_extensions", int)
        if "default_tier_count" in p and p["default_tier_count"] is not None:
            p["default_tier_count"] = str(p["default_tier_count"])
    elif group == "refund":
        move("max_attempts", "payout_retry_attempts", int)
        move("retry_hours", "payout_retry_hours", int)
        move("free_cancel_until_target", "free_cancellation",
             lambda v: "until_target" if v else "never")
    elif group == "money":
        move("rounding_step", "rounding",
             lambda v: {1: "nearest_1", 10: "nearest_10_tiers", 50: "nearest_50_tiers"}
             .get(int(v or 0), "none"))
    elif group == "tax":
        move("vat_percent", "vat_pct", float)
        if "nhil_getfund_percent" in p:
            half = float(p.pop("nhil_getfund_percent") or 0) / 2
            p.setdefault("nhil_pct", half)
            p.setdefault("getfund_pct", half)
        p.pop("tin_on_receipts", None)
    elif group == "notifications":
        p.pop("push_enabled", None)
        p.pop("sms_money_events_only", None)
    return p


def forwards(apps, schema_editor):
    Setting = apps.get_model("platform", "Setting")
    for row in Setting.objects.all():
        new = upgrade(row.group, row.payload)
        if new != row.payload:
            row.payload = new
            row.save(update_fields=["payload"])


class Migration(migrations.Migration):

    dependencies = [
        ('platform', '0004_reportschedule'),
    ]

    operations = [
        migrations.AlterField(model_name='setting', name='group',
                              field=models.CharField(choices=GROUPS, max_length=20, unique=True)),
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
