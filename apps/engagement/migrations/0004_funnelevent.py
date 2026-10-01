# Hand-written for the reports change (2026-09-27).
import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('engagement', '0003_customeraddress'),
        ('campaigns', '0005_campaign_failure_reason'),
        ('accounts', '__first__'),
    ]

    operations = [
        migrations.CreateModel(
            name='FunnelEvent',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('event', models.CharField(choices=[('campaign_view', 'Campaign view'), ('detail_open', 'Opened detail'), ('join_sheet_start', 'Started join sheet'), ('checkout_reached', 'Reached checkout')], max_length=20)),
                ('visitor_key', models.CharField(max_length=64)),
                ('channel', models.CharField(blank=True, max_length=16)),
                ('device', models.CharField(blank=True, max_length=10)),
                ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ('campaign', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='funnel_events', to='campaigns.campaign')),
                ('customer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='accounts.customer')),
            ],
            options={
                'indexes': [models.Index(fields=['event', 'created_at'], name='engagement__event_2b1d0c_idx'), models.Index(fields=['campaign', 'event'], name='engagement__campaig_8f3e41_idx')],
            },
        ),
    ]
