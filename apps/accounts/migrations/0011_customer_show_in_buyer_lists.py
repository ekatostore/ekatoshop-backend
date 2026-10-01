# Hand-written for the shop/checkout/payments change (2026-09-28).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0010_customer_auth'),
    ]

    operations = [
        migrations.AddField(model_name='customer', name='show_in_buyer_lists',
                            field=models.BooleanField(default=True)),
    ]
