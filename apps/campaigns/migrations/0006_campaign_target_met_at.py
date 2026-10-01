# Hand-written for the shop/checkout/payments change (2026-09-28).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('campaigns', '0005_campaign_failure_reason'),
    ]

    operations = [
        migrations.AddField(model_name='campaign', name='target_met_at',
                            field=models.DateTimeField(blank=True, null=True)),
    ]
