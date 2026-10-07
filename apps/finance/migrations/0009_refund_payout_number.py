# Hand-written (2026-10-07): refunds back to source.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0008_transfer_split_refund"),
    ]

    operations = [
        migrations.AddField(
            model_name="refund",
            name="payout_number",
            field=models.CharField(blank=True, max_length=20),
        ),
    ]
