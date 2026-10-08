# Hand-written (2026-10-08): session / sign-in locations change from a guessed town
# ("Prestea, GH") to country + network ("Ghana · MTN"). Clear the old labels; each row is
# re-labelled the next time it's shown (sessions save it; history looks it up).
from django.db import migrations


def clear_old_labels(apps, schema_editor):
    for model in ("StaffSession", "CustomerSession", "StaffLoginAttempt"):
        M = apps.get_model("accounts", model)
        M.objects.exclude(location="").exclude(location__contains="·").exclude(
            location="Local network").update(location="")


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0015_customersession_step_up_at"),
    ]

    operations = [
        migrations.RunPython(clear_old_labels, migrations.RunPython.noop),
    ]
