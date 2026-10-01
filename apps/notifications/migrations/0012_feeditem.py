# Hand-written for the account/orders/notifications change (2026-09-28).
import django.db.models.deletion
import django.utils.timezone
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0011_notification_read_at'),
        ('accounts', '0011_customer_show_in_buyer_lists'),
    ]

    operations = [
        migrations.CreateModel(
            name='FeedItem',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('kind', models.CharField(max_length=24)),
                ('category', models.CharField(max_length=10)),
                ('title', models.CharField(max_length=160)),
                ('body', models.TextField(blank=True)),
                ('link_type', models.CharField(blank=True, max_length=10)),
                ('link_id', models.UUIDField(blank=True, null=True)),
                ('dedupe_key', models.CharField(blank=True, max_length=160, null=True, unique=True)),
                ('created_at', models.DateTimeField(db_index=True, default=django.utils.timezone.now)),
                ('read_at', models.DateTimeField(blank=True, null=True)),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='feed', to='accounts.customer')),
            ],
            options={'ordering': ('-created_at', '-id'),
                     'indexes': [models.Index(fields=['customer', 'read_at', 'created_at'], name='feed_inbox_idx')]},
        ),
    ]
