# Hand-written (2026-10-02).
"""The SMS channel's provider label: it was seeded as "Hubtel", but texts go
through Sailup (apps/common/sailup.py). Only the old seeded value changes - a
label someone typed in Ops is left alone."""
from django.db import migrations


def forwards(apps, schema_editor):
    Config = apps.get_model("notifications", "NotificationChannelConfig")
    Config.objects.filter(channel="sms", provider__in=["Hubtel", ""]).update(provider="Sailup")


def backwards(apps, schema_editor):
    Config = apps.get_model("notifications", "NotificationChannelConfig")
    Config.objects.filter(channel="sms", provider="Sailup").update(provider="Hubtel")


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0014_replace_em_dashes"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
