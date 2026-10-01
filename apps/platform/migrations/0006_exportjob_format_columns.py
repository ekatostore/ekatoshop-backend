# Hand-written for the settings v2 change (2026-09-27).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('platform', '0005_settings_keys_v2'),
    ]

    operations = [
        migrations.AddField(model_name='exportjob', name='format',
                            field=models.CharField(default='csv', max_length=8)),
        migrations.AddField(model_name='exportjob', name='columns',
                            field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name='exportjob', name='download_url',
                            field=models.URLField(blank=True, max_length=500)),
        migrations.AddField(model_name='exportjob', name='expires_at',
                            field=models.DateTimeField(blank=True, null=True)),
    ]
