# Hand-written for the console-gaps change (2026-09-27); mirrors makemigrations output.

import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fulfillment', '0003_remove_supplierpayment_transfer_id'),
    ]

    operations = [
        migrations.AddField(
            model_name='shipment',
            name='warehouse_location',
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AddField(
            model_name='lastmilebooking',
            name='pickup_start',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='lastmilebooking',
            name='pickup_end',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='lastmilebooking',
            name='quoted_cost',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True),
        ),
        migrations.CreateModel(
            name='Courier',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(max_length=80, unique=True)),
                ('contracted', models.BooleanField(default=False)),
                ('phone', models.CharField(blank=True, max_length=20)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={
                'ordering': ('-contracted', 'name'),
                'abstract': False,
            },
        ),
    ]
