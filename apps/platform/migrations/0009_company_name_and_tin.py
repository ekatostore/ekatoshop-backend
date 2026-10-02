# Hand-written (2026-10-01).
"""The company profile as the receipts and purchase orders print it:
- a saved name of exactly "ekatostore"/"ekatoshop" (the old lowercase defaults)
  becomes "Ekatostore"; anything a person typed is left alone;
- the TIN is set to the business's (P0054956811) only if none is saved yet.
Both can be changed later in Ops -> Settings -> All settings -> Company profile."""
from django.db import migrations

TIN = "P0054956811"


def forwards(apps, schema_editor):
    Setting = apps.get_model("platform", "Setting")
    row, _ = Setting.objects.get_or_create(group="company", defaults={"payload": {}})
    payload = dict(row.payload or {})
    changed = False
    if str(payload.get("name", "")).strip() in ("ekatostore", "ekatoshop"):
        payload["name"] = "Ekatostore"
        changed = True
    if not str(payload.get("tin") or "").strip():
        payload["tin"] = TIN
        changed = True
    if changed:
        row.payload = payload
        row.save(update_fields=["payload"])


class Migration(migrations.Migration):

    dependencies = [
        ("platform", "0008_rebrand_company_name"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
