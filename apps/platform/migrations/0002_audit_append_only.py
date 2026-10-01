"""Append-only enforcement for audit_log (PostgreSQL). Mirrors the ledger."""
from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION audit_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_log rows are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER audit_append_only
    BEFORE UPDATE OR DELETE ON platform_auditlog
    FOR EACH ROW EXECUTE FUNCTION audit_block_mutation();
"""
REVERSE = """
DROP TRIGGER IF EXISTS audit_append_only ON platform_auditlog;
DROP FUNCTION IF EXISTS audit_block_mutation();
"""


def apply_t(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(FORWARD)


def drop_t(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(REVERSE)


class Migration(migrations.Migration):
    dependencies = [("platform", "0001_initial")]
    operations = [migrations.RunPython(apply_t, drop_t)]
