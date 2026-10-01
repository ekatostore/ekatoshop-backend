# Hand-written for the catalog/CRM/messaging/analytics change (2026-09-27).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('campaigns', '0004_campaign_closed_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='campaign', name='failure_reason',
            field=models.CharField(blank=True, choices=[('moq_too_high', 'MOQ too high'), ('window_too_short', 'Window too short'), ('price_above_retail', 'Price above retail'), ('other', 'Other')], max_length=24),
        ),
    ]
