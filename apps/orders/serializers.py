import datetime as _dt
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.common.pii import PiiMaskMixin

from apps.common.drf_fields import LenientDecimalField
from . import enums
from .models import Order, OrderEvent, Payment


class CheckoutSerializer(serializers.Serializer):
    campaign_id = serializers.UUIDField()
    tier_id = serializers.UUIDField(required=False, allow_null=True,
                                    help_text="Optional check: 409 tier_changed if the band moved.")
    quantity = serializers.IntegerField(min_value=1)
    address_id = serializers.UUIDField(required=False, allow_null=True,
                                       help_text="A saved address; sets ship_to and delivery fee.")
    region = serializers.CharField(required=False, allow_blank=True, max_length=60)
    ship_to = serializers.DictField(required=False)
    expected_total = LenientDecimalField(
        max_digits=14, decimal_places=2, required=False, allow_null=True,
        help_text="The quote's total; 409 quote_changed if the server's differs.")
    method = serializers.ChoiceField(choices=["card", "momo", "saved_card", "transfer"],
                                     required=False, allow_null=True,
                                     help_text="Omit for the legacy hosted redirect.")
    phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    provider = serializers.ChoiceField(choices=["mtn", "vod", "atl"], required=False,
                                       allow_null=True)
    authorization_id = serializers.UUIDField(required=False, allow_null=True,
                                             help_text="A saved card id (method=saved_card).")
    # legacy: cash / wallet are staff-recorded or implied by use_wallet
    channel = serializers.ChoiceField(choices=["mobile_money", "bank", "card_hosted"],
                                      required=False)
    use_wallet = serializers.BooleanField(required=False)
    source = serializers.ChoiceField(choices=["whatsapp", "sms", "organic", "referral"],
                                     required=False, allow_blank=True)
    device = serializers.ChoiceField(choices=["android", "ios", "web"], required=False,
                                     allow_blank=True)
    delivery_fee = LenientDecimalField(max_digits=14, decimal_places=2, required=False,
                                            allow_null=True,
                                            help_text="Ignored - the server computes it.")


class QuoteSerializer(serializers.Serializer):
    campaign_id = serializers.UUIDField()
    quantity = serializers.IntegerField(min_value=1)
    address_id = serializers.UUIDField(required=False, allow_null=True)
    region = serializers.CharField(required=False, allow_blank=True, max_length=60)
    ship_to = serializers.DictField(required=False, help_text='{"pickup": true} = collect from the warehouse')
    use_wallet = serializers.BooleanField(required=False)


class PayAgainSerializer(serializers.Serializer):
    method = serializers.ChoiceField(choices=["card", "momo", "saved_card", "transfer"])
    purpose = serializers.ChoiceField(choices=["order", "delivery"], required=False,
                                      help_text="delivery = pay the fee difference of a "
                                                "pending address change.")
    phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    provider = serializers.ChoiceField(choices=["mtn", "vod", "atl"], required=False,
                                       allow_null=True)
    authorization_id = serializers.UUIDField(required=False, allow_null=True)


class CustomerOrderSerializer(serializers.ModelSerializer):
    campaign_code = serializers.CharField(source="campaign.code", read_only=True)
    campaign_title = serializers.CharField(source="campaign.title", read_only=True)
    tier_label = serializers.CharField(source="chosen_tier.label", read_only=True)
    can_review = serializers.SerializerMethodField()
    review = serializers.SerializerMethodField()

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_can_review(self, obj):
        """Delivered: the buyer can rate it (or edit their review)."""
        return obj.status == "delivered"

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_review(self, obj):
        from django.core.exceptions import ObjectDoesNotExist

        from apps.engagement.reviews import own_review
        try:
            return own_review(obj.review)
        except ObjectDoesNotExist:   # no review yet
            return None

    payment = serializers.SerializerMethodField()
    ship_to_summary = serializers.SerializerMethodField()
    estimated_delivery = serializers.SerializerMethodField()
    campaign_progress = serializers.SerializerMethodField()
    can_cancel_until = serializers.SerializerMethodField()

    cancel_undo_until = serializers.SerializerMethodField()

    def get_cancel_undo_until(self, obj):
        """While a cancellation is waiting: until when the buyer can undo it."""
        from apps.finance.cancellations import undo_until
        u = undo_until(obj)
        return u.isoformat() if u else None

    handover_code = serializers.SerializerMethodField()

    def get_handover_code(self, obj) -> str | None:
        """Only while it's waiting to be handed over - the buyer gives it at handover."""
        return obj.handover_code if obj.ready_for_handover_at and obj.status != "delivered" else None

    refund_wallet_option = serializers.SerializerMethodField()

    def get_refund_wallet_option(self, obj) -> bool:
        """Cancel sheet: may the buyer choose instant wallet credit instead?"""
        from apps.platform.services import get_setting
        return get_setting("refund", "destination", "original_only") == "original_or_wallet"

    class Meta:
        model = Order
        fields = ["id", "code", "campaign", "campaign_code", "campaign_title",
                  "tier_label", "quantity", "unit_price_locked", "delivery_fee",
                  "vat_amount", "total_amount", "status", "escrow_state",
                  "price_held_until", "payment", "ship_to_summary", "estimated_delivery",
                  "campaign_progress", "can_cancel_until", "created_at", "status_label",
                  "image_url", "shipment", "refund", "cancelled_at", "cancelled_by",
                  "cancel_reason", "campaign_card", "ship_to", "timeline", "events",
                  "status_note", "delivered_at", "can_review", "review", "refund_wallet_option",
                  "handover_code", "ready_for_handover_at", "cancel_undo_until"]

    status_label = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()
    shipment = serializers.SerializerMethodField()
    refund = serializers.SerializerMethodField()
    cancelled_at = serializers.SerializerMethodField()
    cancelled_by = serializers.SerializerMethodField()
    campaign_card = serializers.SerializerMethodField()
    ship_to = serializers.SerializerMethodField()
    timeline = serializers.SerializerMethodField()
    events = serializers.SerializerMethodField()
    status_note = serializers.SerializerMethodField()

    def _detail(self):
        return bool(self.context.get("detail"))

    def get_status_label(self, o) -> str:
        from .buyer import status_label
        return status_label(o)

    def get_image_url(self, o) -> str | None:
        img = next(iter(o.campaign.images.all()), None)
        return img.url if img else None

    def get_shipment(self, o) -> dict | None:
        if not o.shipment_id:
            return None
        from .buyer import STAGE_LABELS
        return {"code": o.shipment.code,
                "stage_label": STAGE_LABELS.get(o.shipment.current_stage)}

    def get_refund(self, o) -> dict | None:
        from .buyer import latest_refund
        return latest_refund(o)

    def get_cancelled_at(self, o) -> _dt.datetime | None:
        from .buyer import cancelled_info
        return cancelled_info(o)[0]

    def get_cancelled_by(self, o) -> str | None:
        from .buyer import cancelled_info
        return cancelled_info(o)[1]

    def get_campaign_card(self, o) -> dict | None:
        from .buyer import campaign_card
        return campaign_card(o) if self._detail() else None

    def get_ship_to(self, o) -> dict | None:
        from .buyer import ship_to
        return ship_to(o) if self._detail() else None

    def get_timeline(self, o) -> list | None:
        from .buyer import timeline
        return timeline(o) if self._detail() else None

    def get_events(self, o) -> list | None:
        from .buyer import events
        return events(o) if self._detail() else None

    def get_status_note(self, o) -> str | None:
        if not self._detail() or not o.shipment_id:
            return None
        return o.shipment.buyer_note or None

    def get_payment(self, o) -> dict | None:
        from apps.common.text import mask_phone
        pays = sorted(o.payments.all(), key=lambda p: p.created_at, reverse=True)
        p = next((x for x in pays if x.status == "succeeded"), pays[0] if pays else None)
        if p is None:
            return None
        return {"status": {"succeeded": "paid", "failed": "failed", "abandoned": "abandoned"}
                .get(p.status, "pending"), "method": p.method or p.channel,
                "provider": p.provider or None,
                "masked_number": mask_phone(o.customer.phone) if p.channel == "mobile_money"
                else None, "card_last4": p.card_last4 or None,
                "reference": p.provider_reference or p.paystack_reference, "paid_at": p.paid_at}

    def get_ship_to_summary(self, o) -> str | None:
        s = o.ship_to_snapshot or {}
        return ", ".join(x for x in (s.get("area"), s.get("city") or s.get("region")) if x) or None

    def get_estimated_delivery(self, o) -> dict | None:
        from apps.campaigns.shop import estimated_delivery
        return None if o.status == "cancelled" else estimated_delivery(o.campaign)

    def get_campaign_progress(self, o) -> dict | None:
        c = o.campaign
        return {"committed_units": c.committed_units, "moq_target": c.moq_target,
                "units_to_go": max(0, c.moq_target - c.committed_units), "deadline": c.deadline}

    def get_can_cancel_until(self, o) -> _dt.datetime | None:
        c = o.campaign
        if o.status == "cancelled" or o.escrow_state != "held" or c.status == "target_met":
            return None
        return c.deadline


class OrderEventSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = OrderEvent
        fields = ["id", "type", "description", "actor", "actor_name", "created_at"]

    @extend_schema_field(OpenApiTypes.STR)
    def get_actor_name(self, obj):
        return obj.actor.full_name if obj.actor_id and obj.actor else None


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = ["id", "channel", "amount", "status", "paystack_reference",
                  "provider", "provider_reference", "card_last4", "quantity_delta",
                  "is_manual", "paid_at", "created_at"]


_STATUS_WORD = {"sms": "SMS", "push": "Push", "whatsapp": "WhatsApp", "email": "Email"}


class AdminOrderSerializer(PiiMaskMixin, serializers.ModelSerializer):
    """Admin order. PO / shipment / refund fields come from annotations added
    by AdminOrderViewSet.get_queryset(); they are null when not applicable."""
    events = serializers.SerializerMethodField()
    payments = PaymentSerializer(many=True, read_only=True)
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    customer_phone = serializers.CharField(source="customer.phone", read_only=True)
    customer_avatar_url = serializers.CharField(source="customer.avatar_url", read_only=True,
                                                allow_null=True, allow_blank=True)
    campaign_code = serializers.CharField(source="campaign.code", read_only=True)
    campaign_title = serializers.CharField(source="campaign.title", read_only=True)
    tier_label = serializers.CharField(source="chosen_tier.label", read_only=True)
    tier_sequence = serializers.IntegerField(source="chosen_tier.sequence", read_only=True)
    product_title = serializers.CharField(source="campaign.product.title", read_only=True)
    product_sku = serializers.CharField(source="campaign.product.sku_code", read_only=True)
    product_image = serializers.SerializerMethodField()
    purchase_order_id = serializers.UUIDField(read_only=True, allow_null=True, default=None)
    po_code = serializers.CharField(read_only=True, allow_null=True, default=None)
    shipment_stage = serializers.CharField(read_only=True, allow_null=True, default=None)
    shipment_location = serializers.SerializerMethodField()
    refund_id = serializers.UUIDField(read_only=True, allow_null=True, default=None)
    refund_status = serializers.CharField(read_only=True, allow_null=True, default=None)
    region = serializers.SerializerMethodField()
    next_action = serializers.SerializerMethodField()

    class Meta:
        model = Order
        fields = ["id", "code", "customer", "customer_name", "customer_phone", "customer_avatar_url",
                  "campaign", "campaign_code", "campaign_title",
                  "product_title", "product_sku", "product_image",
                  "chosen_tier", "tier_label", "tier_sequence", "quantity",
                  "unit_price_locked", "delivery_fee", "vat_amount", "total_amount",
                  "status", "escrow_state", "is_held", "hold_reason", "hold_reason_code",
                  "placed_via", "ship_to_snapshot", "region", "cancel_reason",
                  "ready_for_handover_at", "handed_over_at",
                  "purchase_order_id", "po_code",
                  "shipment_id", "shipment_stage", "shipment_location",
                  "refund_id", "refund_status", "next_action",
                  "events", "payments", "created_at", "updated_at"]

    @extend_schema_field(OpenApiTypes.URI)
    def get_product_image(self, obj):
        campaign = obj.campaign
        imgs = list(campaign.images.all())
        if imgs:
            return imgs[0].url
        media = [m for m in campaign.product.media.all() if m.kind == "image"]
        return media[0].url if media else None

    @extend_schema_field(OpenApiTypes.STR)
    def get_region(self, obj):
        snap = obj.ship_to_snapshot or {}
        return snap.get("region") or None

    @extend_schema_field(OpenApiTypes.STR)
    def get_shipment_location(self, obj):
        stage = getattr(obj, "shipment_stage", None)
        if not stage:
            return None
        origin = getattr(obj, "shipment_origin", "") or ""
        dest = getattr(obj, "shipment_destination", "") or ""
        warehouse = getattr(obj, "shipment_warehouse", "") or ""
        if stage == "dispatched":
            return origin or None
        if stage == "in_transit":
            return f"{origin} → {dest}".strip(" →") or None
        if stage == "customs":
            return dest or None
        return warehouse or dest or None   # warehouse / out_for_delivery / delivered

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_next_action(self, obj):
        from . import enums
        refund_status = getattr(obj, "refund_status", None)
        if obj.status == enums.OrderStatus.CANCELLED:
            if refund_status == "failed":
                return {"code": "resolve_refund", "label": "Resolve failed refund"}
            if refund_status == "queued":
                return {"code": "approve_refund", "label": "Approve refund"}
            return None
        if obj.escrow_state == enums.EscrowState.PENDING:
            return {"code": "await_payment", "label": "Awaiting payment"}
        if obj.is_held:
            return {"code": "review_hold", "label": "Review hold"}
        if refund_status in ("queued", "failed"):   # partial refund on a live order
            return ({"code": "approve_refund", "label": "Approve refund"}
                    if refund_status == "queued"
                    else {"code": "resolve_refund", "label": "Resolve failed refund"})
        if obj.status == enums.OrderStatus.ORDERED:
            return {"code": "chase_supplier", "label": "Chase supplier"}
        stage = getattr(obj, "shipment_stage", None)
        if obj.status == enums.OrderStatus.IN_TRANSIT and stage == "warehouse":
            return {"code": "book_last_mile", "label": "Book last mile"}
        return None

    @extend_schema_field(OrderEventSerializer(many=True))
    def get_events(self, obj):
        events = OrderEventSerializer(obj.events.all(), many=True).data
        if not self.context.get("with_notifications"):
            return events
        from apps.notifications.models import Notification
        notes = (Notification.objects.filter(related_order_id=obj.id)
                 .select_related("template").order_by("-created_at")[:50])
        rows = list(events) + [{
            "id": str(n.id), "type": "notification",
            "description": " · ".join(filter(None, [
                f"{_STATUS_WORD.get(n.channel, n.channel)} {n.status}",
                n.template.key if n.template_id and n.template else None])),
            "actor": None, "actor_name": None, "created_at": n.created_at.isoformat()}
            for n in notes]
        return sorted(rows, key=lambda r: str(r["created_at"]), reverse=True)


class HoldSerializer(serializers.Serializer):
    held = serializers.BooleanField()
    reason = serializers.CharField(required=False, allow_blank=True, default="",
                                   max_length=255, help_text="Buyer-facing reason.")
    reason_code = serializers.CharField(required=False, allow_blank=True, default="",
                                        max_length=40)
    note = serializers.CharField(required=False, allow_blank=True, default="",
                                 help_text="Staff-only; written to the timeline.")
    notify_buyer = serializers.BooleanField(required=False, default=False)


class StaffCancelSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="",
                                   max_length=500)
    refund_to = serializers.ChoiceField(choices=["original", "wallet"], default="original")
    notify_buyer = serializers.BooleanField(required=False, default=True)


class ChangeQuantitySerializer(serializers.Serializer):
    quantity = serializers.IntegerField(min_value=1)
    notify_buyer = serializers.BooleanField(required=False, default=True)


class ChangeQuantityResponse(serializers.Serializer):
    payment_link = serializers.CharField(allow_null=True)
    refund_code = serializers.CharField(allow_null=True)
    new_total = serializers.CharField()


class OrderFacetsResponse(serializers.Serializer):
    total = serializers.IntegerField()
    by_status = serializers.DictField(child=serializers.IntegerField())
    refund_open = serializers.IntegerField()
    held = serializers.IntegerField()


class RecordManualPaymentSerializer(serializers.Serializer):
    amount = LenientDecimalField(max_digits=14, decimal_places=2, required=False,
                                      help_text="Defaults to the order total.")
    channel = serializers.ChoiceField(choices=enums.PaymentChannel.choices, required=False,
                                      default=enums.PaymentChannel.MOBILE_MONEY)
    reference = serializers.CharField(required=False, allow_blank=True, default="")
    paid_at = serializers.DateTimeField(required=False)
    note = serializers.CharField(required=False, allow_blank=True, default="")
    provider = serializers.CharField(required=False, allow_blank=True, default="",
                                     max_length=40, help_text='e.g. "MTN MoMo", "GCB Bank"')
    payer_phone = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=20,
        help_text="The MoMo number that paid (recommended for Mobile Money): refunds go back to it.")

    def validate(self, attrs):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from apps.accounts.services import normalize_phone
        # Optional (older callers don't send it). Without it, a refund of this payment waits
        # for an Owner-approved destination - slower, never misdirected. Ops asks for it.
        number = (attrs.get("payer_phone") or "").strip()
        if number:
            try:
                attrs["payer_phone"] = normalize_phone(number)
            except DjangoValidationError:
                raise serializers.ValidationError({"payer_phone": "Enter a valid phone number."}) from None
        return attrs



class _TrackingEventOut(serializers.Serializer):
    to_stage = serializers.CharField()
    stage_date = serializers.CharField(allow_null=True)
    new_eta = serializers.CharField(allow_null=True, required=False)


class _TrackingStageOut(serializers.Serializer):
    key = serializers.ChoiceField(choices=["factory", "sea", "customs", "warehouse", "delivered"])
    label = serializers.CharField()
    place = serializers.CharField(allow_null=True)
    date = serializers.CharField(allow_null=True)
    estimated = serializers.BooleanField()
    state = serializers.ChoiceField(choices=["done", "current", "upcoming"])


class _TrackingUpdateOut(serializers.Serializer):
    at = serializers.CharField(allow_null=True)
    text = serializers.CharField()


class _DateWindowOut(serializers.Serializer):
    to = serializers.CharField()

    def get_fields(self):
        fields = super().get_fields()
        fields["from"] = serializers.CharField()      # "from" is a Python keyword
        return fields


class OrderTrackingOut(serializers.Serializer):
    """GET shop/orders/{id}/tracking/ - before shipping the lists are empty and
    most fields null, with detail "Not yet shipped."."""
    shipment_code = serializers.CharField(allow_null=True)
    mode = serializers.CharField(allow_null=True)
    route = serializers.CharField(allow_null=True)
    stage = serializers.CharField(allow_null=True)
    stage_label = serializers.CharField(allow_null=True, required=False)
    eta = serializers.CharField(allow_null=True)
    exception = serializers.BooleanField()
    events = _TrackingEventOut(many=True)
    batch_units = serializers.IntegerField(allow_null=True, required=False)
    last_update_at = serializers.DateTimeField(allow_null=True, required=False)
    delivery_estimate = _DateWindowOut(allow_null=True, required=False)
    stages = _TrackingStageOut(many=True)
    updates = _TrackingUpdateOut(many=True)
    buyer_note = serializers.CharField(allow_null=True, required=False)
    delay_note = serializers.CharField(allow_null=True, required=False)
    detail = serializers.CharField(required=False)
