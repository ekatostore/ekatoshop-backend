# Hand-written for the ekatoshop -> ekatostore rename (2026-09-27).
"""A saved company name of exactly "ekatoshop" (the old default) becomes
"ekatostore". Anything else a person typed is left alone."""
from django.db import migrations


def forwards(apps, schema_editor):
    Setting = apps.get_model("platform", "Setting")
    row = Setting.objects.filter(group="company").first()
    if row and str((row.payload or {}).get("name", "")).strip().lower() == "ekatoshop":
        payload = dict(row.payload)
        payload["name"] = "ekatostore"
        row.payload = payload
        row.save(update_fields=["payload"])


class Migration(migrations.Migration):

    dependencies = [
        ('platform', '0007_auditlog_immutable'),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
