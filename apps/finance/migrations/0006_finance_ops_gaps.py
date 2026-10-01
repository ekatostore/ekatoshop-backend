# Hand-written for the finance/ops gaps change (2026-09-27); mirrors makemigrations output.
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('finance', '0005_alter_transfer_recipient_code'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(model_name='refund', name='failure_code',
                            field=models.CharField(blank=True, max_length=30)),
        migrations.AddField(model_name='refund', name='resolution_note',
                            field=models.TextField(blank=True)),
        migrations.AddField(model_name='refund', name='notify_buyer',
                            field=models.BooleanField(default=True)),
        migrations.AddField(model_name='refund', name='pending_number',
                            field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='refund', name='pending_number_by',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='reconciliationrun', name='accepted_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='reconciliationrun', name='accepted_by',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='reconciliationline', name='resolution_note',
                            field=models.TextField(blank=True)),
        migrations.AddField(model_name='reconciliationline', name='resolved_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='reconciliationline', name='resolved_by',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name='reconciliationline', name='phone',
                            field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='reconciliationline', name='ledger_label',
                            field=models.CharField(blank=True, max_length=160)),
        migrations.AddField(model_name='reconciliationline', name='order_id',
                            field=models.UUIDField(blank=True, null=True)),
        migrations.AddField(model_name='reconciliationline', name='refund_id',
                            field=models.UUIDField(blank=True, null=True)),
    ]
