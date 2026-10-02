# Hand-written (2026-10-02).
"""Incoterms carry a named place ("FOB Guangzhou", "CIF Tema"): 12 characters
rejected any city longer than 8 letters. Widening only - no data changes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fulfillment", "0006_shipment_buyer_notes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="purchaseorder",
            name="incoterm",
            field=models.CharField(blank=True, max_length=64),
        ),
    ]
