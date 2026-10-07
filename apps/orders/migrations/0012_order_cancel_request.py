# Hand-written (2026-10-07): undo cancel window.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0011_order_handover"),
    ]

    operations = [
        migrations.AddField(model_name="order", name="cancel_requested_at",
                            field=models.DateTimeField(blank=True, db_index=True, null=True)),
        migrations.AddField(model_name="order", name="cancel_request_reason",
                            field=models.CharField(blank=True, max_length=1000)),
        migrations.AddField(model_name="order", name="cancel_request_to_wallet",
                            field=models.BooleanField(default=False)),
    ]
