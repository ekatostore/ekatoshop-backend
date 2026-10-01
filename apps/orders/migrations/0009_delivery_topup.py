# Hand-written for the delivery top-up / split refunds change (2026-09-28).
from django.db import migrations, models


def backfill_purpose(apps, schema_editor):
    Payment = apps.get_model("orders", "Payment")
    Payment.objects.filter(quantity_delta__gt=0).update(purpose="quantity")


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0008_payment_methods'),
    ]

    operations = [
        migrations.AddField(model_name='payment', name='purpose',
                            field=models.CharField(default='order', max_length=10)),
        migrations.AddField(model_name='order', name='pending_ship_to',
                            field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name='order', name='pending_delivery_fee',
                            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
        migrations.AddField(model_name='order', name='pending_wallet_part',
                            field=models.DecimalField(decimal_places=2, default=0, max_digits=10)),
        migrations.AddField(model_name='order', name='pending_ship_to_expires_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.RunPython(backfill_purpose, migrations.RunPython.noop),
    ]
