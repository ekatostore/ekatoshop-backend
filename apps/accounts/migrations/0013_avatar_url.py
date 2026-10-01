# Hand-written for profile photos (2026-09-29).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0012_customer_prefs_pending_phone'),
    ]

    operations = [
        migrations.AddField(model_name='customer', name='avatar_url',
                            field=models.URLField(blank=True, default='', max_length=500)),
        migrations.AddField(model_name='staffuser', name='avatar_url',
                            field=models.URLField(blank=True, default='', max_length=500)),
    ]
