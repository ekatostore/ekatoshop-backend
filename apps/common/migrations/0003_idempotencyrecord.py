# Hand-written for the console-gaps change (2026-09-27); mirrors makemigrations output.

import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('common', '0002_outboxevent_attempts'),
    ]

    operations = [
        migrations.CreateModel(
            name='IdempotencyRecord',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('scope', models.CharField(max_length=80)),
                ('key', models.CharField(max_length=80)),
                ('status_code', models.PositiveSmallIntegerField(default=200)),
                ('response', models.JSONField(default=dict)),
            ],
            options={
                'ordering': ('-created_at',),
                'abstract': False,
                'constraints': [models.UniqueConstraint(fields=('scope', 'key'), name='uniq_idempotency_scope_key')],
            },
        ),
    ]
