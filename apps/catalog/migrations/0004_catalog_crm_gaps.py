# Hand-written for the catalog/CRM/messaging/analytics change (2026-09-27).
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('catalog', '0003_product_supplier_unit_cost_cny'),
    ]

    operations = [
        migrations.AlterField(
            model_name='category', name='duty_class',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='categories', to='catalog.dutyclass', help_text="Required on root categories; blank on a subcategory = inherit the parent's."),
        ),
        migrations.AddField(model_name='category', name='is_visible',
                            field=models.BooleanField(default=True, help_text='Shown in customer Browse.')),
        migrations.AddField(model_name='category', name='image_url',
                            field=models.URLField(blank=True, max_length=500)),
        migrations.AddField(model_name='product', name='local_retail_ref',
                            field=models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True, help_text='What it retails for locally (GHS), for price comparison.')),
    ]
