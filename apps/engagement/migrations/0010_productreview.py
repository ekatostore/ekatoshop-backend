# Hand-written (2026-10-05): verified product reviews.
import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("engagement", "0009_supportthread_assigned_to"),
        ("orders", "0010_order_delivered_at"),
        ("catalog", "0007_incoterm_named_place"),
        ("campaigns", "0006_campaign_target_met_at"),
        ("accounts", "0013_avatar_url"),
    ]

    operations = [
        migrations.CreateModel(
            name="ProductReview",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("rating", models.PositiveSmallIntegerField()),
                ("body", models.TextField(blank=True, max_length=1000)),
                ("photos", models.JSONField(blank=True, default=list)),
                ("status", models.CharField(choices=[("published", "Published"), ("hidden", "Hidden")], default="published", max_length=10)),
                ("hidden_reason", models.CharField(blank=True, max_length=200)),
                ("campaign", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="reviews", to="campaigns.campaign")),
                ("customer", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="reviews", to="accounts.customer")),
                ("order", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name="review", to="orders.order")),
                ("product", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="reviews", to="catalog.product")),
            ],
            options={"ordering": ("-created_at",), "abstract": False},
        ),
        migrations.AddConstraint(
            model_name="productreview",
            constraint=models.CheckConstraint(condition=models.Q(("rating__gte", 1), ("rating__lte", 5)), name="review_rating_1_to_5"),
        ),
        migrations.AddIndex(
            model_name="productreview",
            index=models.Index(fields=["product", "status", "-created_at"], name="review_product_idx"),
        ),
    ]
