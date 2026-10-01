# Hand-written for the finance/ops gaps change (2026-09-27); mirrors makemigrations output.
import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fulfillment', '0004_console_gaps'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(model_name='purchaseorder', name='deposit_sent_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='purchaseorder', name='deposit_confirmed_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='purchaseorder', name='received_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='purchaseorder', name='sent_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='purchaseorder', name='sent_to',
                            field=models.CharField(blank=True, max_length=254)),
        migrations.AddField(model_name='purchaseorder', name='freight_est_ghs',
                            field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name='purchaseorder', name='duty_est_ghs',
                            field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name='supplierpayment', name='amount_cny',
                            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
        migrations.AddField(model_name='supplierpayment', name='method',
                            field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='shipment', name='stage_estimates',
                            field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name='shipment', name='freight_trued_up_ghs',
                            field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.AddField(model_name='shipment', name='duty_trued_up_ghs',
                            field=models.DecimalField(decimal_places=2, default=0, max_digits=14)),
        migrations.CreateModel(
            name='ShipmentCost',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('kind', models.CharField(choices=[('freight', 'Freight'), ('duty', 'Import duty & clearing')], max_length=10)),
                ('amount_ghs', models.DecimalField(decimal_places=2, max_digits=14)),
                ('vendor', models.CharField(blank=True, max_length=120)),
                ('reference', models.CharField(blank=True, max_length=64)),
                ('paid_at', models.DateTimeField()),
                ('note', models.TextField(blank=True)),
                ('variance_ghs', models.DecimalField(decimal_places=2, default=0, max_digits=14)),
                ('recorded_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('shipment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='costs', to='fulfillment.shipment')),
            ],
            options={'ordering': ('-created_at',), 'abstract': False},
        ),
    ]
