# Hand-written for the shop/checkout/payments change (2026-09-28).
import django.db.models.deletion
from datetime import timedelta
from django.db import migrations, models


def set_expiry(apps, schema_editor):
    PR = apps.get_model("engagement", "ProductRequest")
    for r in PR.objects.filter(expires_at__isnull=True):
        PR.objects.filter(pk=r.pk).update(expires_at=r.created_at + timedelta(days=90))


class Migration(migrations.Migration):

    dependencies = [
        ('engagement', '0004_funnelevent'),
        ('campaigns', '0006_campaign_target_met_at'),
    ]

    operations = [
        migrations.AddField(model_name='productrequest', name='group',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='members', to='engagement.productrequest')),
        migrations.AddField(model_name='productrequest', name='campaign',
                            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='product_requests', to='campaigns.campaign')),
        migrations.AddField(model_name='productrequest', name='expires_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.AlterField(model_name='productrequest', name='status',
                              field=models.CharField(choices=[('open', 'Open'), ('gauging', 'Gauging demand'), ('no_supplier', 'No supplier yet'), ('seeded', 'Seeded a campaign'), ('closed', 'Closed')], default='open', max_length=12)),
        migrations.RunPython(set_expiry, migrations.RunPython.noop),
    ]
