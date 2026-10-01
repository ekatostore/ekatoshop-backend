# Hand-written for the finance/ops gaps change (2026-09-27); mirrors makemigrations output.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('campaigns', '0003_campaign_supplier_unit_cost_variant'),
    ]

    operations = [
        migrations.AddField(
            model_name='campaign',
            name='closed_at',
            field=models.DateTimeField(blank=True, db_index=True, null=True, help_text='When selling stopped: deadline passed, failed or cancelled.'),
        ),
    ]
