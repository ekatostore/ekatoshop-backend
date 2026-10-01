# Hand-written for Resend email delivery tracking (2026-09-30).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0012_feeditem"),
    ]

    operations = [
        migrations.AlterField(
            model_name="notification",
            name="status",
            field=models.CharField(
                choices=[("queued", "Queued"), ("sent", "Sent"), ("delivered", "Delivered"), ("bounced", "Bounced"),
                         ("complained", "Marked as spam"), ("failed", "Failed"), ("skipped", "Skipped")],
                db_index=True, default="queued", max_length=10),
        ),
        migrations.CreateModel(
            name="EmailSuppression",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("email", models.EmailField(max_length=254, unique=True)),
                ("reason", models.CharField(choices=[("bounced", "Bounced"), ("complained", "Marked as spam"), ("suppressed", "Suppressed by Resend")], max_length=12)),
                ("detail", models.CharField(blank=True, max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["-created_at"]},
        ),
    ]
