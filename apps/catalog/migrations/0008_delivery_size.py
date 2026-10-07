# Hand-written (2026-10-07): delivery size classes (size x zone delivery pricing).
from django.db import migrations, models

SIZES = [("small", "Small (phones, accessories)"), ("medium", "Medium (laptops, small appliances)"),
         ("large", "Large (fridges, sofas, big TVs)"), ("xl", "Extra large (tricycles, motorbikes, vehicles)")]

# A first guess from each category's name - Ops can change any of them.
GUESS = [
    ("xl", ("tricycle", "motorbike", "motorcycle", "generator", "vehicle", "car ", "cars", "keke", "okada", "scooter")),
    ("large", ("fridge", "refrigerator", "freezer", "washing", "sofa", "furniture", "bed", "mattress", "cooker",
               "air condition", "aircon", "wardrobe", "dining")),
    ("small", ("phone", "accessor", "earbud", "earphone", "headphone", "watch", "power bank", "charger", "cable",
               "case", "audio", "wearable")),
]


def guess(apps, schema_editor):
    Category = apps.get_model("catalog", "Category")
    for c in Category.objects.all():
        name = f" {c.name} ".lower()
        for size, words in GUESS:
            if any(w in name for w in words):
                c.delivery_size = size
                c.save(update_fields=["delivery_size"])
                break


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0007_incoterm_named_place"),
    ]

    operations = [
        migrations.AddField(model_name="category", name="delivery_size",
                            field=models.CharField(choices=SIZES, default="medium", max_length=8)),
        migrations.AddField(model_name="product", name="delivery_size",
                            field=models.CharField(blank=True, choices=SIZES, default="", max_length=8)),
        migrations.RunPython(guess, migrations.RunPython.noop),
    ]
