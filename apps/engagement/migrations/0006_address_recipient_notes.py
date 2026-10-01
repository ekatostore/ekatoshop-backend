# Hand-written for the account/orders/notifications change (2026-09-28).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('engagement', '0005_productrequest_group_campaign'),
    ]

    operations = [
        migrations.AddField(model_name='customeraddress', name='recipient_name',
                            field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name='customeraddress', name='notes',
                            field=models.CharField(blank=True, max_length=255)),
    ]
