# Hand-written for the account/orders/notifications change (2026-09-28).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fulfillment', '0005_finance_ops_gaps'),
    ]

    operations = [
        migrations.AddField(model_name='shipment', name='buyer_note', field=models.TextField(blank=True)),
        migrations.AddField(model_name='shipment', name='delay_note', field=models.TextField(blank=True)),
    ]
