"""
DB-level append-only enforcement for the journal tables (PostgreSQL).

A BEFORE UPDATE OR DELETE trigger raises, so nothing — not the ORM, not a stray
query, not a bug in a future phase — can mutate a posted journal row. Corrections
must be reversing entries. Skipped on non-Postgres backends. (In production this
is belt-and-braces with revoking UPDATE/DELETE on the app DB role.)
"""
from django.db import migrations

FORWARD = """
CREATE OR REPLACE FUNCTION ledger_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'ledger rows are append-only';
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER je_append_only
    BEFORE UPDATE OR DELETE ON ledger_journalentry
    FOR EACH ROW EXECUTE FUNCTION ledger_block_mutation();

CREATE TRIGGER jl_append_only
    BEFORE UPDATE OR DELETE ON ledger_journalline
    FOR EACH ROW EXECUTE FUNCTION ledger_block_mutation();
"""

REVERSE = """
DROP TRIGGER IF EXISTS je_append_only ON ledger_journalentry;
DROP TRIGGER IF EXISTS jl_append_only ON ledger_journalline;
DROP FUNCTION IF EXISTS ledger_block_mutation();
"""


def apply_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(FORWARD)


def drop_triggers(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(REVERSE)


class Migration(migrations.Migration):
    dependencies = [("ledger", "0002_seed_chart")]
    operations = [migrations.RunPython(apply_triggers, drop_triggers)]
