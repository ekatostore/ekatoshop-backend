# Hand-written for the catalog/CRM/messaging/analytics change (2026-09-27).
import django.db.models.deletion
import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('engagement', '0002_customernote_secureformlink_supportthread_and_more'),
        ('accounts', '__first__'),
    ]

    operations = [
        migrations.CreateModel(
            name='CustomerAddress',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('label', models.CharField(blank=True, max_length=40)),
                ('line1', models.CharField(max_length=160)),
                ('line2', models.CharField(blank=True, max_length=160)),
                ('area', models.CharField(blank=True, max_length=80)),
                ('city', models.CharField(blank=True, max_length=80)),
                ('region', models.CharField(blank=True, max_length=60)),
                ('contact_phone', models.CharField(blank=True, max_length=20)),
                ('delivery_fee', models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
                ('is_default', models.BooleanField(default=False)),
                ('customer', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='addresses', to='accounts.customer')),
            ],
            options={'ordering': ('-is_default', '-created_at'), 'abstract': False},
        ),
    ]
