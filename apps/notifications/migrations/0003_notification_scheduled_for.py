# Hand-written for the console-gaps change (2026-09-27); mirrors makemigrations output.

from django.db import migrations, models


def skip_stale_queued(apps, schema_editor):
    """Rows written as 'queued' before this release (campaign nudges) were never
    delivered because nothing sent them. The new dispatcher would send them now,
    possibly weeks late, so retire them instead."""
    Notification = apps.get_model("notifications", "Notification")
    Notification.objects.filter(status="queued").update(
        status="skipped", error="queued before dispatcher existed; not sent")


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0002_seed_templates'),
    ]

    operations = [
        migrations.AddField(
            model_name='notification',
            name='scheduled_for',
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.RunPython(skip_stale_queued, migrations.RunPython.noop),
    ]
