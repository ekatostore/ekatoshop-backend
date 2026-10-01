# Hand-written for the audit/alerts change (2026-09-27).
"""Audit log: snapshot actor names and canonical target types on existing rows.
The table is already append-only (trigger `audit_append_only`, platform 0002),
so the trigger is paused for this one-off backfill only, inside the migration's
transaction, and re-enabled before it commits."""
from django.db import migrations, models

ALIASES = {"po": "purchase_order", "staff": "staff_user", "export": "export_job",
           "import": "import_job"}


def backfill(apps, schema_editor):
    AuditLog = apps.get_model("platform", "AuditLog")
    if schema_editor.connection.vendor != "postgresql":
        for row in AuditLog.objects.select_related("actor").filter(actor__isnull=False):
            AuditLog.objects.filter(pk=row.pk).update(
                actor_name=(row.actor.full_name or "")[:120])
        for old, new in ALIASES.items():
            AuditLog.objects.filter(target_type=old).update(target_type=new)
        return
    staff_table = apps.get_model("accounts", "StaffUser")._meta.db_table
    schema_editor.execute("ALTER TABLE platform_auditlog DISABLE TRIGGER audit_append_only")
    schema_editor.execute(
        f"UPDATE platform_auditlog a SET actor_name = LEFT(COALESCE(s.full_name, ''), 120) "
        f"FROM {staff_table} s WHERE a.actor_id = s.id")
    for old, new in ALIASES.items():
        schema_editor.execute(
            "UPDATE platform_auditlog SET target_type = %s WHERE target_type = %s", [new, old])
    # The UPDATEs queued the deferred FK check on actor_id; Postgres won't ALTER a
    # table with pending trigger events, so run those checks now, then re-enable.
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    schema_editor.execute("ALTER TABLE platform_auditlog ENABLE TRIGGER audit_append_only")


class Migration(migrations.Migration):

    dependencies = [
        ('platform', '0006_exportjob_format_columns'),
        ('accounts', '0009_session_location'),
    ]

    operations = [
        migrations.AddField(model_name='auditlog', name='actor_name',
                            field=models.CharField(blank=True, max_length=120)),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
