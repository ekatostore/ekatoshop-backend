# Hand-written (2026-10-07): protected payout number + account lock.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0013_avatar_url"),
    ]

    operations = [
        migrations.AddField(model_name="customer", name="payout_set_at",
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="customer", name="payout_hold_until",
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="customer", name="payout_needs_review",
                            field=models.BooleanField(default=False)),
        migrations.AddField(model_name="customer", name="payouts_frozen",
                            field=models.BooleanField(default=False)),
    ]
