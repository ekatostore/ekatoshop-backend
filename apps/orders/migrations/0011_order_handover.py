# Hand-written (2026-10-07): proof of delivery (handover code).
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("orders", "0010_order_delivered_at"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(model_name="order", name="handover_code",
                            field=models.CharField(blank=True, max_length=6)),
        migrations.AddField(model_name="order", name="ready_for_handover_at",
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="order", name="handed_over_at",
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="order", name="handed_over_by",
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                                    related_name="+", to=settings.AUTH_USER_MODEL)),
        migrations.AddField(model_name="order", name="handover_attempts",
                            field=models.PositiveSmallIntegerField(default=0)),
    ]
