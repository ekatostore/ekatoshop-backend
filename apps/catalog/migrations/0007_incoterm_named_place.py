# Hand-written (2026-10-02).
"""Incoterms carry a named place ("FOB Guangzhou", "CIF Tema"): 12 characters
rejected any city longer than 8 letters. Widening only - no data changes."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0006_category_slug_description"),
    ]

    operations = [
        migrations.AlterField(
            model_name="supplier",
            name="incoterm",
            field=models.CharField(blank=True, max_length=64),
        ),
    ]
