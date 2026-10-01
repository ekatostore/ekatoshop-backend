# Hand-written for the shop/checkout/payments change (2026-09-28).
import django.db.models.deletion
import uuid
from django.db import migrations, models

import apps.common.fields


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0006_order_source_device_cash'),
        ('accounts', '0010_customer_auth'),
    ]

    operations = [
        migrations.AddField(model_name='order', name='price_held_until',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='payment', name='method',
                            field=models.CharField(blank=True, max_length=12)),
        migrations.AddField(model_name='payment', name='charge_status',
                            field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='payment', name='display_text',
                            field=models.CharField(blank=True, max_length=255)),
        migrations.AddField(model_name='payment', name='expires_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='payment', name='last_verified_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='payment', name='transfer_details',
                            field=models.JSONField(blank=True, default=dict)),
        migrations.AlterField(model_name='payment', name='status',
                              field=models.CharField(choices=[('pending', 'Pending'), ('confirming', 'Confirming'), ('succeeded', 'Succeeded'), ('failed', 'Failed'), ('abandoned', 'Abandoned (superseded or expired)')], db_index=True, default='pending', max_length=12)),
        migrations.CreateModel(
            name='SavedCard',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('authorization_code', apps.common.fields.EncryptedTextField()),
                ('signature', models.CharField(max_length=64)),
                ('brand', models.CharField(blank=True, max_length=20)),
                ('last4', models.CharField(blank=True, max_length=4)),
                ('exp_month', models.CharField(blank=True, max_length=2)),
                ('exp_year', models.CharField(blank=True, max_length=4)),
                ('bank', models.CharField(blank=True, max_length=80)),
                ('email', models.EmailField(blank=True, max_length=254)),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='saved_cards', to='accounts.customer')),
            ],
            options={'ordering': ('-created_at',), 'abstract': False,
                     'constraints': [models.UniqueConstraint(fields=('customer', 'signature'), name='uniq_saved_card_signature')]},
        ),
    ]
