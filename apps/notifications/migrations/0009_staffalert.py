# Hand-written for the audit/alerts change (2026-09-27).
import django.db.models.deletion
import django.utils.timezone
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0008_seed_campaign_event_templates'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='StaffAlert',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('kind', models.CharField(max_length=40)),
                ('area', models.CharField(blank=True, max_length=30)),
                ('tone', models.CharField(choices=[('good', 'good'), ('warn', 'warn'), ('bad', 'bad'), ('info', 'info'), ('neutral', 'neutral')], default='info', max_length=8)),
                ('title', models.CharField(max_length=120)),
                ('body', models.CharField(blank=True, max_length=240)),
                ('target_type', models.CharField(blank=True, max_length=40)),
                ('target_id', models.UUIDField(blank=True, null=True)),
                ('target_ref', models.CharField(blank=True, max_length=64)),
                ('dedupe_key', models.CharField(blank=True, max_length=120, null=True)),
                ('created_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('read_at', models.DateTimeField(blank=True, null=True)),
                ('recipient', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='alerts', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-created_at', '-id'),
                'indexes': [models.Index(fields=['recipient', 'read_at', 'created_at'], name='staffalert_inbox_idx'), models.Index(fields=['recipient', 'dedupe_key'], name='staffalert_dedupe_idx')],
            },
        ),
    ]
