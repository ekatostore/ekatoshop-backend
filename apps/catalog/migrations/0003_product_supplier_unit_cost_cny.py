# Hand-written for the finance/ops gaps change (2026-09-27); mirrors makemigrations output.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0002_category_uniq_root_category_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='product',
            name='supplier_unit_cost_cny',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True, help_text='Ex-works unit price from the default supplier (CNY).'),
        ),
    ]
