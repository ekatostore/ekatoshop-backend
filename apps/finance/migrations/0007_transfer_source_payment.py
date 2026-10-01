# Hand-written for the account/orders/notifications change (2026-09-28).
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0006_finance_ops_gaps'),
        ('orders', '0007_checkout_payments'),
    ]

    operations = [
        migrations.AddField(model_name='transfer', name='source_payment',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='reversals', to='orders.payment')),
        migrations.AlterField(model_name='transfer', name='destination',
                              field=models.CharField(choices=[('bank', 'Bank'), ('momo', 'Mobile money'), ('original', 'Back to the paying card / wallet')], max_length=8)),
    ]
