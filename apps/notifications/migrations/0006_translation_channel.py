# Hand-written for the catalog/CRM/messaging/analytics change (2026-09-27).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('notifications', '0005_seed_shipment_stage_templates'),
    ]

    operations = [
        migrations.RemoveConstraint(model_name='messagetemplatetranslation',
                                    name='uniq_template_language'),
        migrations.AddField(model_name='messagetemplatetranslation', name='channel',
                            field=models.CharField(blank=True, default='', max_length=10)),
        migrations.AddConstraint(
            model_name='messagetemplatetranslation',
            constraint=models.UniqueConstraint(fields=('template', 'language', 'channel'),
                                               name='uniq_template_language_channel'),
        ),
    ]
