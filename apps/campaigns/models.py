"""
Pre-order campaigns & buyer-selectable tiers (Phase 3).

A campaign wraps a catalog product + supplier with an MOQ target, an extendable
deadline, buyer-selectable GHS price tiers, a per-buyer cap, and dual-currency
landed cost with an FX snapshot taken at publish. Lifecycle transitions are
guarded (see services.py). `committed_units` is a denormalised counter that the
orders flow (Phase 5) increments race-safely; tiers/MOQ freeze once the first
buyer pays (`tiers_locked`).
"""
from decimal import Decimal

from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedUUIDModel

from .enums import CampaignStatus


class FxRate(TimeStampedUUIDModel):
    """CNY->GHS rate (Bank of Ghana + safety buffer). Snapshotted onto campaigns/POs."""

    date = models.DateField()
    source = models.CharField(max_length=40, default="Bank of Ghana")
    cny_to_ghs = models.DecimalField(max_digits=10, decimal_places=4)
    buffer_pct = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("2.00"))

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("-date",)
        constraints = [
            models.UniqueConstraint(fields=["date", "source"], name="uniq_fx_date_source"),
        ]

    @property
    def effective_rate(self) -> Decimal:
        return self.cny_to_ghs * (Decimal("1") + self.buffer_pct / Decimal("100"))

    @classmethod
    def current(cls):
        return cls.objects.order_by("-date").first()

    def __str__(self):
        return f"{self.date} 1CNY={self.cny_to_ghs}GHS (+{self.buffer_pct}%)"


class Campaign(TimeStampedUUIDModel):
    code = models.CharField(max_length=12, unique=True)
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT,
                                related_name="campaigns")
    supplier = models.ForeignKey("catalog.Supplier", on_delete=models.PROTECT,
                                 related_name="campaigns")
    category = models.ForeignKey("catalog.Category", on_delete=models.PROTECT,
                                 related_name="campaigns")
    relaunch_of = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="relaunches")

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=CampaignStatus.choices,
                              default=CampaignStatus.DRAFT, db_index=True)

    moq_target = models.PositiveIntegerField()
    committed_units = models.PositiveIntegerField(
        default=0, help_text="Denormalised; incremented race-safely by the orders flow.")
    per_buyer_cap = models.PositiveIntegerField(null=True, blank=True)

    deadline = models.DateTimeField()
    original_deadline = models.DateTimeField(null=True, blank=True)
    extensions_used = models.PositiveSmallIntegerField(default=0)
    keep_selling_after_moq = models.BooleanField(default=False)

    # Dual-currency landed cost; GHS + fx snapshot are frozen at publish.
    landed_cost_cny = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    landed_cost_ghs = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    fx_rate = models.ForeignKey(FxRate, on_delete=models.PROTECT, null=True, blank=True,
                                related_name="campaigns")

    supplier_unit_cost_cny = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True,
        help_text="Ex-works unit price the supplier charges (excl. freight + duty). "
                  "When set, POs are issued at this price and the PO preview splits "
                  "out freight + duty; otherwise landed cost is used.")
    failure_reason = models.CharField(
        max_length=24, blank=True,
        choices=[("moq_too_high", "MOQ too high"), ("window_too_short", "Window too short"),
                 ("price_above_retail", "Price above retail"), ("other", "Other")])
    target_met_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text="When selling stopped: deadline passed, failed or cancelled.")
    variant_label = models.CharField(
        max_length=80, blank=True, help_text="Variant shown on the PO line, e.g. '220V GH plug'.")
    supplier_product_url = models.URLField(
        max_length=500, blank=True,
        help_text="Supplier listing (e.g. a 1688.com URL) for reordering.")
    tiers_locked = models.BooleanField(
        default=False, help_text="True once the first buyer pays; tiers/MOQ then immutable.")
    published_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="campaigns_created")

    class Meta(TimeStampedUUIDModel.Meta):
        indexes = [models.Index(fields=["status", "deadline"])]

    def __str__(self):
        return f"{self.code} - {self.title}"

    @property
    def progress(self) -> float:
        if not self.moq_target:
            return 0.0
        return round(min(self.committed_units / self.moq_target, 1.0), 4)

    @property
    def is_structurally_editable(self) -> bool:
        """MOQ/tiers may change only while still a draft and not yet locked."""
        return self.status == CampaignStatus.DRAFT and not self.tiers_locked


class CampaignTier(TimeStampedUUIDModel):
    """A buyer-selectable pricing option (decision #2: buyer picks the tier)."""

    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="tiers")
    label = models.CharField(max_length=30)
    sequence = models.PositiveSmallIntegerField()
    unit_price_ghs = models.DecimalField(max_digits=14, decimal_places=2)
    min_quantity = models.PositiveIntegerField(null=True, blank=True)
    max_quantity = models.PositiveIntegerField(null=True, blank=True)
    perks = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("sequence",)
        constraints = [
            models.UniqueConstraint(fields=["campaign", "sequence"],
                                    name="uniq_campaign_tier_sequence"),
        ]

    def __str__(self):
        return f"{self.campaign.code}:{self.label} @ {self.unit_price_ghs}"


class CampaignImage(TimeStampedUUIDModel):
    campaign = models.ForeignKey(Campaign, on_delete=models.CASCADE, related_name="images")
    url = models.URLField(max_length=500)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("sort_order",)

    def __str__(self):
        return f"{self.campaign.code}:image"
