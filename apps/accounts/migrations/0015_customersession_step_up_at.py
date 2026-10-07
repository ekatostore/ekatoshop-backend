# Hand-written (2026-10-07): checkout step-up on new devices.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0014_customer_payout_protection"),
    ]

    operations = [
        migrations.AddField(model_name="customersession", name="step_up_at",
                            field=models.DateTimeField(blank=True, null=True)),
    ]
