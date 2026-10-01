# Hand-written for the console-gaps change (2026-09-27); mirrors makemigrations output.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('campaigns', '0002_campaign_supplier_product_url'),
    ]

    operations = [
        migrations.AddField(
            model_name='campaign',
            name='supplier_unit_cost_cny',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True, help_text="Ex-works unit price the supplier charges (excl. freight + duty). When set, POs are issued at this price and the PO preview splits out freight + duty; otherwise landed cost is used."),
        ),
        migrations.AddField(
            model_name='campaign',
            name='variant_label',
            field=models.CharField(blank=True, max_length=80, help_text="Variant shown on the PO line, e.g. '220V GH plug'."),
        ),
    ]
