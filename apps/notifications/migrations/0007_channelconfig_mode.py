# Hand-written for the settings v2 change (2026-09-27).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0006_translation_channel'),
    ]

    operations = [
        migrations.AddField(
            model_name='notificationchannelconfig', name='mode',
            field=models.CharField(choices=[('all', 'All messages'), ('receipts_only', 'Receipts only')], default='all', max_length=16),
        ),
    ]
