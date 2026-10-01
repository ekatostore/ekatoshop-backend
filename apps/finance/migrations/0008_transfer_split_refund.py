# Hand-written for the delivery top-up / split refunds change (2026-09-28).
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0007_transfer_source_payment'),
    ]

    operations = [
        migrations.AddField(model_name='transfer', name='split_refund',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='parts', to='finance.refund')),
    ]
