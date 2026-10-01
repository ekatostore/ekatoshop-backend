# Hand-written for the catalog/CRM/messaging/analytics change (2026-09-27).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0005_console_gaps'),
    ]

    operations = [
        migrations.AddField(model_name='order', name='source',
                            field=models.CharField(blank=True, db_index=True, max_length=16)),
        migrations.AddField(model_name='order', name='device',
                            field=models.CharField(blank=True, db_index=True, max_length=10)),
        migrations.AlterField(
            model_name='payment', name='channel',
            field=models.CharField(choices=[('mobile_money', 'Mobile money'), ('bank', 'Bank transfer'), ('card_hosted', 'Card (Paystack-hosted)'), ('wallet', 'Wallet credit'), ('cash', 'Cash (collected by staff)')], max_length=16),
        ),
    ]
