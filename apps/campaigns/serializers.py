from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field, extend_schema_serializer
from rest_framework import serializers

from apps.common.drf_fields import LenientDecimalField, lenient_decimal_mapping
from apps.notifications.enums import Channel as CommsChannel   # labelled: matches CommsChannelEnum in the API docs
from .models import Campaign, CampaignImage, CampaignTier, FxRate


# --- FX -------------------------------------------------------------------
class FxRateSerializer(serializers.ModelSerializer):
    effective_rate = LenientDecimalField(max_digits=12, decimal_places=4, read_only=True)

    class Meta:
        model = FxRate
        fields = ["id", "date", "source", "cny_to_ghs", "buffer_pct",
                  "effective_rate", "created_at"]
        read_only_fields = ["id", "created_at"]


# --- Tiers / images -------------------------------------------------------
class CampaignTierSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampaignTier
        fields = ["id", "campaign", "label", "sequence", "unit_price_ghs",
                  "min_quantity", "max_quantity", "perks", "is_active"]
        read_only_fields = ["id"]

    def validate(self, attrs):
        lo = attrs.get("min_quantity", getattr(self.instance, "min_quantity", None))
        hi = attrs.get("max_quantity", getattr(self.instance, "max_quantity", None))
        if lo is not None and hi is not None and lo > hi:
            raise serializers.ValidationError(
                {"min_quantity": "min_quantity cannot exceed max_quantity."})
        return attrs


class CampaignImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampaignImage
        fields = ["id", "campaign", "url", "sort_order"]
        read_only_fields = ["id"]


# --- Admin (full) ---------------------------------------------------------
class CampaignAdminSerializer(serializers.ModelSerializer):
    # Amounts typed by staff ("24,999", "¥ 24,999.00") are accepted - see apps/common/drf_fields.py.
    serializer_field_mapping = lenient_decimal_mapping()

    tiers = CampaignTierSerializer(many=True, read_only=True)
    images = CampaignImageSerializer(many=True, read_only=True)
    progress = serializers.FloatField(read_only=True)
    product_title = serializers.CharField(source="product.title", read_only=True)
    product_sku = serializers.CharField(source="product.sku_code", read_only=True)
    supplier_name = serializers.CharField(source="supplier.company_name", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    held_ghs = serializers.SerializerMethodField()
    participants_count = serializers.SerializerMethodField()
    current_tier = serializers.SerializerMethodField()
    share_url = serializers.SerializerMethodField()
    broadcast = serializers.SerializerMethodField()
    purchase_order_id = serializers.UUIDField(read_only=True, allow_null=True, default=None)
    po_code = serializers.CharField(read_only=True, allow_null=True, default=None)
    po_issued = serializers.SerializerMethodField()
    extensions_remaining = serializers.SerializerMethodField()
    refund_pending = serializers.SerializerMethodField()

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_refund_pending(self, obj):
        return bool(obj.status == "closing" and obj.closed_at
                    and obj.committed_units < obj.moq_target)

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_po_issued(self, obj):
        return getattr(obj, "purchase_order_id", None) is not None

    @extend_schema_field(OpenApiTypes.INT)
    def get_extensions_remaining(self, obj):
        limit = self.context.get("extension_limit")
        if limit is None:
            from . import services
            limit = services.extension_limit()
            self.context["extension_limit"] = limit
        return max(0, int(limit) - obj.extensions_used)

    @extend_schema_field(OpenApiTypes.STR)
    def get_held_ghs(self, obj):
        from decimal import Decimal

        from django.db.models import Sum
        v = getattr(obj, "held_ghs", None)
        if v is None:
            from apps.orders.models import Order
            v = Order.objects.filter(campaign=obj, escrow_state="held").aggregate(
                s=Sum("total_amount"))["s"] or Decimal("0.00")
        return str(v)

    @extend_schema_field(OpenApiTypes.INT)
    def get_participants_count(self, obj):
        v = getattr(obj, "participants_count", None)
        if v is None:
            from apps.orders.models import Order
            v = (Order.objects.filter(campaign=obj, escrow_state="held")
                 .values("customer").distinct().count())
        return int(v)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_current_tier(self, obj):
        from . import services
        t = services.current_tier_for(obj, list(obj.tiers.all()))
        if not t:
            return None
        return {"id": str(t.id), "sequence": t.sequence,
                "unit_price_ghs": str(t.unit_price_ghs)}

    @extend_schema_field(OpenApiTypes.STR)
    def get_share_url(self, obj):
        from . import services
        return services.share_url(obj)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_broadcast(self, obj):
        return getattr(obj, "_broadcast", None)

    class Meta:
        model = Campaign
        fields = [
            "id", "code", "product", "product_title", "product_sku",
            "supplier", "supplier_name", "category", "category_name", "relaunch_of",
            "title", "description", "status", "moq_target", "committed_units",
            "per_buyer_cap", "deadline", "original_deadline", "extensions_used",
            "keep_selling_after_moq", "landed_cost_cny", "landed_cost_ghs",
            "supplier_unit_cost_cny", "variant_label",
            "fx_rate", "tiers_locked", "published_at", "progress",
            "supplier_product_url", "held_ghs", "participants_count",
            "current_tier", "share_url", "broadcast",
            "purchase_order_id", "po_code", "po_issued", "extensions_remaining",
            "closed_at", "refund_pending", "failure_reason",
            "tiers", "images", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "code", "status", "committed_units", "original_deadline",
            "extensions_used", "landed_cost_ghs", "fx_rate", "tiers_locked",
            "published_at", "created_at", "updated_at",
        ]

    def validate(self, attrs):
        # Structural fields freeze once the campaign leaves draft / locks.
        if self.instance and not self.instance.is_structurally_editable:
            for f in ("moq_target", "per_buyer_cap", "deadline"):
                if f in attrs and attrs[f] != getattr(self.instance, f):
                    raise serializers.ValidationError(
                        {f: "Cannot change this after publish / once tiers are locked. "
                            "Use the extend-deadline action for the deadline."})
        return attrs


# --- Customer-safe (public) ----------------------------------------------
class CustomerTierSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampaignTier
        fields = ["id", "label", "sequence", "unit_price_ghs",
                  "min_quantity", "max_quantity", "perks"]


class ShopTierOut(CustomerTierSerializer):
    """A tier as the shop sees it: which band the campaign is in now."""
    state = serializers.ChoiceField(choices=["closed", "current", "upcoming"])
    units_to_unlock = serializers.IntegerField()

    class Meta(CustomerTierSerializer.Meta):
        fields = CustomerTierSerializer.Meta.fields + ["state", "units_to_unlock"]


class ShopTimelineStepOut(serializers.Serializer):
    stage = serializers.CharField()
    label = serializers.CharField()
    date = serializers.CharField(allow_null=True)
    estimated = serializers.BooleanField()
    state = serializers.ChoiceField(choices=["done", "current", "upcoming"])


class ShopDateWindowOut(serializers.Serializer):
    to = serializers.CharField()

    def get_fields(self):
        fields = super().get_fields()
        fields["from"] = serializers.CharField()      # "from" is a Python keyword
        return fields


class CustomerCampaignSerializer(serializers.ModelSerializer):
    """
    Public shop view. Deliberately omits landed cost, supplier, FX, margins,
    created_by - customers must never see cost/supplier internals.
    """
    tiers = serializers.SerializerMethodField()
    images = CampaignImageSerializer(many=True, read_only=True)
    progress = serializers.FloatField(read_only=True)
    product_title = serializers.CharField(source="product.title", read_only=True)
    product_specs = serializers.JSONField(source="product.specs", read_only=True)
    category_id = serializers.UUIDField(source="category.id", read_only=True)
    category_name = serializers.CharField(source="category.name", read_only=True)
    category_slug = serializers.CharField(source="category.slug", read_only=True)

    class Meta:
        model = Campaign
        fields = [
            "id", "code", "title", "description", "status",
            "moq_target", "committed_units", "progress", "per_buyer_cap",
            "deadline", "keep_selling_after_moq",
            "product_title", "product_specs", "category_id", "category_name", "category_slug",
            "current_tier_id", "tiers", "images", "retail_price_ghs", "buyers_count",
            "units_to_go", "published_at", "target_met_at", "estimated_delivery",
            "closed_at", "failure_reason_public", "relaunch_interest", "is_saved", "timeline",
            "price_breakdown", "review_summary",
        ]

    current_tier_id = serializers.SerializerMethodField()
    price_breakdown = serializers.SerializerMethodField()
    review_summary = serializers.SerializerMethodField()

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_price_breakdown(self, obj):
        """Detail only: how the current price is built up (setting campaign.price_breakdown)."""
        if not self.context.get("detail"):
            return None
        current, _ = self._states(obj)
        if current is None:
            return None
        from .breakdown import price_breakdown
        return price_breakdown(obj, current.unit_price_ghs)

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_review_summary(self, obj):
        """Detail only: verified reviews of this product across all its group buys."""
        if not self.context.get("detail"):
            return None
        from apps.engagement.reviews import summary
        return summary(obj.product_id)
    retail_price_ghs = serializers.SerializerMethodField()
    buyers_count = serializers.IntegerField(read_only=True, default=0)
    units_to_go = serializers.IntegerField(read_only=True, default=None)
    estimated_delivery = serializers.SerializerMethodField()
    failure_reason_public = serializers.SerializerMethodField()
    relaunch_interest = serializers.SerializerMethodField()
    is_saved = serializers.SerializerMethodField()
    timeline = serializers.SerializerMethodField()

    def _states(self, obj):
        cache = self.context.setdefault("_tier_states", {})
        if obj.id not in cache:
            from apps.orders.pricing import tier_states
            cache[obj.id] = tier_states(obj)
        return cache[obj.id]

    @extend_schema_field(OpenApiTypes.UUID)
    def get_current_tier_id(self, obj):
        current, _ = self._states(obj)
        return str(current.id) if current else None

    @extend_schema_field(ShopTierOut(many=True))
    def get_tiers(self, obj):
        _, rows = self._states(obj)
        out = []
        for t, state, unlock in rows:
            d = CustomerTierSerializer(t).data
            d.update(state=state, units_to_unlock=unlock)
            out.append(d)
        return out

    @extend_schema_field(serializers.CharField(allow_null=True, help_text="Decimal string, e.g. \"5600.00\"."))
    def get_retail_price_ghs(self, obj):
        v = obj.product.local_retail_ref
        return str(v) if v is not None else None

    @extend_schema_field(ShopDateWindowOut(allow_null=True))
    def get_estimated_delivery(self, obj):
        from .shop import estimated_delivery
        return estimated_delivery(obj) if obj.status != "failed" else None

    @extend_schema_field(OpenApiTypes.STR)
    def get_failure_reason_public(self, obj):
        from .shop import FAILURE_PUBLIC
        return FAILURE_PUBLIC.get(obj.failure_reason or "") if obj.status == "failed" else None

    @extend_schema_field(OpenApiTypes.INT)
    def get_relaunch_interest(self, obj):
        if obj.status != "failed":
            return None
        from apps.engagement.models import RestockSubscription
        return RestockSubscription.objects.filter(campaign=obj).count()

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_is_saved(self, obj):
        customer = self.context.get("customer")
        if customer is None:
            return None
        saved = self.context.setdefault("_saved_ids", None)
        if saved is None:
            from apps.engagement.models import SavedCampaign
            saved = set(SavedCampaign.objects.filter(customer=customer)
                        .values_list("campaign_id", flat=True))
            self.context["_saved_ids"] = saved
        return obj.id in saved

    @extend_schema_field(ShopTimelineStepOut(many=True, allow_null=True))
    def get_timeline(self, obj):
        if not self.context.get("detail"):
            return None
        from .shop import timeline
        return timeline(obj)


# --- Action inputs --------------------------------------------------------
class ExtendDeadlineSerializer(serializers.Serializer):
    new_deadline = serializers.DateTimeField()
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    notify_buyers = serializers.BooleanField(required=False, default=False)


class CancelCampaignSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")


# --- Ops metrics response shapes ----------------------------------------
class CampaignSummaryResponse(serializers.Serializer):
    live = serializers.IntegerField()
    near_moq = serializers.IntegerField()
    closing_24h = serializers.IntegerField()
    # null unless the caller has ledger_finance:view
    funds_held_ghs = serializers.CharField(allow_null=True)
    refund_liability_ghs = serializers.CharField(allow_null=True)


class _StatTier(serializers.Serializer):
    tier_id = serializers.UUIDField()
    sequence = serializers.IntegerField()
    unit_price_ghs = serializers.CharField()
    units = serializers.IntegerField()


class _StatDay(serializers.Serializer):
    date = serializers.DateField()
    units = serializers.IntegerField()


class _StatLatest(serializers.Serializer):
    customer_name = serializers.CharField()
    units = serializers.IntegerField()
    created_at = serializers.DateTimeField()


class CampaignStatsResponse(serializers.Serializer):
    participants = serializers.IntegerField()
    avg_units_per_buyer = serializers.CharField()
    held_ghs = serializers.CharField()
    projected_units_at_close = serializers.IntegerField()
    blended_margin_pct = serializers.CharField()
    tiers = _StatTier(many=True)
    daily_commitments = _StatDay(many=True)
    latest = _StatLatest(many=True)


# --- Nudge -------------------------------------------------------------
@extend_schema_serializer(component_name="Nudge")
class NudgeRequestSerializer(serializers.Serializer):
    template = serializers.CharField(default="campaign_nudge")
    channels = serializers.ListField(
        child=serializers.ChoiceField(choices=CommsChannel.choices),
        allow_empty=False)
    audience = serializers.ChoiceField(
        choices=["participants", "saved", "category_list"], default="participants")
    body = serializers.CharField(required=False, allow_blank=True, default="",
                                 max_length=1000, help_text="Edited message text.")
    customer_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list,
        help_text="Message selected: only these customers (skips the cooldown).")
    send_at = serializers.DateTimeField(required=False, allow_null=True, default=None,
                                        help_text="Schedule; omit or past = send now.")


class NudgeResponse(serializers.Serializer):
    queued = serializers.DictField(child=serializers.IntegerField())
    scheduled_for = serializers.DateTimeField(allow_null=True)


class NudgeTestSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=["sms", "whatsapp", "email"])   # same order as MessageChannelEnum
    body = serializers.CharField(required=False, allow_blank=True, default="",
                                 max_length=1000)


class NudgeTestResponse(serializers.Serializer):
    status = serializers.CharField()
    channel = serializers.CharField()
    to = serializers.CharField()


class AudienceRowSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    size = serializers.IntegerField()
    sendable = serializers.BooleanField()
    reason = serializers.CharField(required=False)


# --- Publish notify body ------------------------------------------------
class PublishNotifySerializer(serializers.Serializer):
    whatsapp_list_id = serializers.UUIDField(required=False, allow_null=True)
    push = serializers.BooleanField(default=False)
    sms = serializers.BooleanField(default=False)


class PublishRequestSerializer(serializers.Serializer):
    notify = PublishNotifySerializer(required=False)


# --- Atomic create (nested tiers + image_urls) --------------------------
class _NewTierSerializer(serializers.Serializer):
    label = serializers.CharField(max_length=30)
    sequence = serializers.IntegerField()
    unit_price_ghs = LenientDecimalField(max_digits=14, decimal_places=2)
    min_quantity = serializers.IntegerField(required=False, allow_null=True)
    max_quantity = serializers.IntegerField(required=False, allow_null=True)
    perks = serializers.DictField(required=False)


class CampaignCreateSerializer(serializers.ModelSerializer):
    source_request = serializers.UUIDField(
        required=False, allow_null=True, write_only=True,
        help_text="The buyer request this campaign was made from: links its demand group straight away (draft or live).")
    # Amounts typed by staff ("24,999", "¥ 24,999.00") are accepted - see apps/common/drf_fields.py.
    serializer_field_mapping = lenient_decimal_mapping()

    tiers = _NewTierSerializer(many=True, required=False)
    image_urls = serializers.ListField(
        child=serializers.URLField(max_length=500), required=False)

    class Meta:
        model = Campaign
        fields = ["product", "supplier", "category", "title", "description",
                  "moq_target", "per_buyer_cap", "deadline", "keep_selling_after_moq",
                  "landed_cost_cny", "landed_cost_ghs", "fx_rate",
                  "supplier_unit_cost_cny", "variant_label",
                  "supplier_product_url", "tiers", "image_urls", "source_request"]
