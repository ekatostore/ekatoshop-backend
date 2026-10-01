# Hand-written for the settings v2 change (2026-09-27).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0004_catalog_crm_gaps'),
    ]

    operations = [
        migrations.AddField(model_name='dutyclass', name='hs_codes',
                            field=models.CharField(blank=True, max_length=120, help_text='e.g. "8517 · 8528"')),
    ]
