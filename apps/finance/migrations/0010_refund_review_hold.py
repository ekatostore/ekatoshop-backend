# Hand-written (2026-10-07): fast refunds - held for review.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("finance", "0009_refund_payout_number"),
    ]

    operations = [
        migrations.AddField(model_name="refund", name="held_for_review",
                            field=models.BooleanField(db_index=True, default=False)),
        migrations.AddField(model_name="refund", name="review_reason",
                            field=models.CharField(blank=True, max_length=200)),
    ]
