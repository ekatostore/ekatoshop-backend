# Hand-written for the account/orders/notifications change (2026-09-28).
import django.db.models.deletion
import uuid
from django.db import migrations, models


def _base():
    return [('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
            ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
            ('updated_at', models.DateTimeField(auto_now=True))]


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0007_checkout_payments'),
        ('accounts', '0011_customer_show_in_buyer_lists'),
    ]

    operations = [
        migrations.AddField(model_name='payment', name='payer_phone',
                            field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='savedcard', name='is_default',
                            field=models.BooleanField(default=False)),
        migrations.CreateModel(
            name='SavedMomo',
            fields=_base() + [
                ('phone', models.CharField(max_length=20)),
                ('provider', models.CharField(max_length=4)),
                ('account_name', models.CharField(blank=True, max_length=120)),
                ('verified_at', models.DateTimeField(blank=True, null=True)),
                ('is_default', models.BooleanField(default=False)),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='saved_momo', to='accounts.customer')),
            ],
            options={'ordering': ('-created_at',), 'abstract': False,
                     'constraints': [models.UniqueConstraint(fields=('customer', 'phone'), name='uniq_saved_momo_phone')]},
        ),
        migrations.CreateModel(
            name='MethodVerification',
            fields=_base() + [
                ('kind', models.CharField(max_length=6)),
                ('reference', models.CharField(max_length=64, unique=True)),
                ('status', models.CharField(default='pending', max_length=12)),
                ('charge_status', models.CharField(blank=True, max_length=20)),
                ('display_text', models.CharField(blank=True, max_length=255)),
                ('access_code', models.CharField(blank=True, max_length=80)),
                ('refunded', models.BooleanField(default=False)),
                ('failure_reason', models.CharField(blank=True, max_length=255)),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='method_verifications', to='accounts.customer')),
                ('saved_momo', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='verifications', to='orders.savedmomo')),
            ],
            options={'ordering': ('-created_at',), 'abstract': False},
        ),
    ]
