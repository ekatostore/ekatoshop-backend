# Hand-written for the account/orders/notifications change (2026-09-28).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0011_customer_show_in_buyer_lists'),
    ]

    operations = [
        migrations.AddField(model_name='customer', name='notification_prefs',
                            field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name='customer', name='pending_phone',
                            field=models.CharField(blank=True, max_length=20)),
    ]
