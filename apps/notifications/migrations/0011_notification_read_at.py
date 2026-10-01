# Hand-written for the shop/checkout/payments change (2026-09-28).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0010_rebrand_ekatostore'),
    ]

    operations = [
        migrations.AddField(model_name='notification', name='read_at',
                            field=models.DateTimeField(blank=True, null=True)),
    ]
