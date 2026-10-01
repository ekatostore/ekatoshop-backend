# Hand-written fix (2026-09-28): 0005 re-declared ProductRequest.status without
# db_index=True, which drops the index. Put the index back, but only if it's
# missing: a locally generated migration may already have recreated it.
import copy

from django.db import migrations, models

CHOICES = [('open', 'Open'), ('gauging', 'Gauging demand'), ('no_supplier', 'No supplier yet'),
           ('seeded', 'Seeded a campaign'), ('closed', 'Closed')]


def ensure_status_index(apps, schema_editor):
    Model = apps.get_model("engagement", "ProductRequest")
    table = Model._meta.db_table
    with schema_editor.connection.cursor() as cursor:
        constraints = schema_editor.connection.introspection.get_constraints(cursor, table)
    if any(c.get("index") and c.get("columns") == ["status"] for c in constraints.values()):
        return
    old = Model._meta.get_field("status")
    new = copy.deepcopy(old)
    new.db_index = True
    schema_editor.alter_field(Model, old, new)


class Migration(migrations.Migration):

    dependencies = [
        ('engagement', '0006_address_recipient_notes'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(ensure_status_index,
                                                      migrations.RunPython.noop)],
            state_operations=[migrations.AlterField(
                model_name='productrequest', name='status',
                field=models.CharField(choices=CHOICES, db_index=True, default='open',
                                       max_length=12))],
        ),
    ]
