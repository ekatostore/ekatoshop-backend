# Hand-written (2026-10-08): accounts confirmed by email (countries we can't text).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0016_relabel_locations"),
    ]

    operations = [
        migrations.AddField(
            model_name="customer", name="verified_via",
            field=models.CharField(choices=[("sms", "Text message"), ("email", "Email")], default="sms", max_length=8),
        ),
    ]
