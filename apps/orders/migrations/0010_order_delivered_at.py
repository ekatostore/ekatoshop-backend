# Hand-written for the help & support change (2026-09-28).
from django.db import migrations, models


def backfill(apps, schema_editor):
    Order = apps.get_model("orders", "Order")
    Event = apps.get_model("fulfillment", "ShipmentEvent")
    for o in Order.objects.filter(status="delivered", delivered_at__isnull=True,
                                  shipment_id__isnull=False):
        ev = Event.objects.filter(shipment_id=o.shipment_id, to_stage="delivered") \
            .order_by("-created_at").first()
        Order.objects.filter(pk=o.pk).update(delivered_at=ev.created_at if ev else o.updated_at)


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0009_delivery_topup'),
        ('fulfillment', '0006_shipment_buyer_notes'),
    ]

    operations = [
        migrations.AddField(model_name='order', name='delivered_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
