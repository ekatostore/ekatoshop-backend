# Hand-written for the customer auth change (2026-09-27).
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0009_session_location'),
    ]

    operations = [
        migrations.AddField(model_name='customer', name='failed_login_count', field=models.PositiveSmallIntegerField(default=0)),
        migrations.AddField(model_name='customer', name='locked_until', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='customer', name='email_verified', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='customer', name='email_verified_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='customer', name='google_sub', field=models.CharField(blank=True, max_length=64, null=True, unique=True)),
        migrations.AddField(model_name='customer', name='terms_version', field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='customer', name='terms_accepted_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='customer', name='terms_accepted_ip', field=models.GenericIPAddressField(blank=True, null=True)),
        migrations.AddField(model_name='customer', name='marketing_whatsapp_opt_in', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='customer', name='marketing_opt_in_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='customer', name='reset_nonce', field=models.CharField(blank=True, max_length=32)),
        migrations.AddField(model_name='customersession', name='idle_ttl_seconds',
                            field=models.PositiveIntegerField(blank=True, null=True)),
        migrations.AddField(model_name='staffsession', name='idle_ttl_seconds',
                            field=models.PositiveIntegerField(blank=True, null=True)),
        migrations.CreateModel(
            name='OtpSendLog',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('phone', models.CharField(db_index=True, max_length=20)),
                ('ip', models.GenericIPAddressField(blank=True, null=True)),
                ('channel', models.CharField(default='sms', max_length=8)),
                ('purpose', models.CharField(max_length=16)),
                ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
            ],
            options={'indexes': [models.Index(fields=['phone', 'created_at'], name='otpsend_phone_idx'), models.Index(fields=['ip', 'created_at'], name='otpsend_ip_idx')]},
        ),
    ]
