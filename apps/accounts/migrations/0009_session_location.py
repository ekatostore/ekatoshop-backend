# Hand-written for the IP location change (2026-09-27).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0008_staff_account_roles_matrix'),
    ]

    operations = [
        migrations.AddField(model_name='staffsession', name='location',
                            field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name='staffsession', name='country_code',
                            field=models.CharField(blank=True, max_length=2)),
        migrations.AddField(model_name='customersession', name='location',
                            field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name='customersession', name='country_code',
                            field=models.CharField(blank=True, max_length=2)),
        migrations.AddField(model_name='staffloginattempt', name='location',
                            field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name='staffloginattempt', name='country_code',
                            field=models.CharField(blank=True, max_length=2)),
    ]
