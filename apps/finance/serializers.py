import datetime as _dt
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.common.drf_fields import LenientDecimalField
from . import enums
from .models import Refund, Transfer


class TransferSerializer(serializers.ModelSerializer):
    class Meta:
        model = Transfer
        fields = ["id", "purpose", "destination", "amount", "fee", "status",
                  "paystack_transfer_code", "reference", "failure_reason",
                  "completed_at", "created_at"]


class RefundSerializer(serializers.ModelSerializer):
    order_code = serializers.CharField(source="order.code", read_only=True)
    customer_name = serializers.CharField(
        source="order.customer.full_name", read_only=True)
    campaign_code = serializers.CharField(source="order.campaign.code", read_only=True)
    campaign_title = serializers.CharField(source="order.campaign.title", read_only=True)
    campaign_id = serializers.UUIDField(source="order.campaign_id", read_only=True)
    customer_id = serializers.UUIDField(source="order.customer_id", read_only=True)
    customer_phone = serializers.CharField(source="order.customer.phone", read_only=True)
    destination_provider = serializers.SerializerMethodField()
    destination_masked = serializers.SerializerMethodField()
    awaiting_number_approval = serializers.SerializerMethodField()
    pending_number_masked = serializers.SerializerMethodField()

    class Meta:
        model = Refund
        fields = ["id", "code", "order", "order_code", "customer_id", "customer_name",
                  "customer_phone", "campaign_id", "campaign_code", "campaign_title",
                  "amount", "destination_method", "destination_provider",
                  "destination_masked", "status", "failure_code", "failure_reason",
                  "resolution", "resolution_note", "attempts", "last_attempt_at",
                  "escalated", "notify_buyer", "awaiting_number_approval",
                  "pending_number_masked", "sla_due_at", "completed_at", "created_at", "held_for_review", "review_reason"]

    def _is_wallet(self, obj):
        return obj.resolution == "store_credit" or obj.destination_method == "wallet"

    @extend_schema_field(OpenApiTypes.STR)
    def get_destination_provider(self, obj):
        from .services import refund_destination
        return refund_destination(obj)["provider"]

    @extend_schema_field(OpenApiTypes.STR)
    def get_destination_masked(self, obj):
        from .services import refund_destination
        return refund_destination(obj)["masked"]

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_awaiting_number_approval(self, obj):
        return bool(obj.pending_number)

    @extend_schema_field(OpenApiTypes.STR)
    def get_pending_number_masked(self, obj):
        from apps.common.text import mask_phone
        return mask_phone(obj.pending_number) if obj.pending_number else None


class CustomerRefundSerializer(serializers.ModelSerializer):
    order_code = serializers.CharField(source="order.code", read_only=True)
    campaign_title = serializers.CharField(source="order.campaign.title", read_only=True)
    can_take_store_credit = serializers.SerializerMethodField()

    class Meta:
        model = Refund
        fields = ["id", "code", "order", "order_code", "campaign_title", "amount", "status",
                  "resolution", "sla_due_at", "completed_at", "created_at",
                  "can_take_store_credit", "destination_method", "destination_provider",
                  "destination_masked", "reason", "expected_by", "failure", "next_action",
                  "retry_at", "ticket"]

    failure = serializers.SerializerMethodField()
    next_action = serializers.SerializerMethodField()
    retry_at = serializers.SerializerMethodField()
    ticket = serializers.SerializerMethodField()

    def _fail(self, obj):
        cache = self.context.setdefault("_refund_fail", {})
        if obj.id not in cache:
            from apps.engagement.support import refund_failure_payload
            cache[obj.id] = refund_failure_payload(obj)
        return cache[obj.id]

    def get_failure(self, obj) -> dict | None:
        return self._fail(obj)["failure"]

    def get_next_action(self, obj) -> str:
        return self._fail(obj)["next_action"]

    def get_retry_at(self, obj) -> _dt.datetime | None:
        return self._fail(obj)["retry_at"]

    def get_ticket(self, obj) -> dict | None:
        return self._fail(obj)["ticket"]

    destination_method = serializers.SerializerMethodField()
    destination_provider = serializers.SerializerMethodField()
    destination_masked = serializers.SerializerMethodField()
    reason = serializers.SerializerMethodField()
    expected_by = serializers.DateTimeField(source="sla_due_at", read_only=True)

    def _dest(self, obj):
        from .services import refund_destination
        return refund_destination(obj)

    def get_destination_method(self, obj) -> str | None:
        return self._dest(obj)["method"]

    def get_destination_provider(self, obj) -> str | None:
        return self._dest(obj)["provider"]

    def get_destination_masked(self, obj) -> str | None:
        return self._dest(obj)["masked"]

    def get_reason(self, obj) -> str:
        o = obj.order
        if o.cancel_reason == "campaign_failed":
            return "campaign_failed"
        if o.events.filter(type="cancelled_by_staff").exists():
            return "staff"
        return "buyer_cancelled"

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_can_take_store_credit(self, obj) -> bool:
        return obj.status in ("queued", "failed") and obj.amount > 0


class ApproveNumberSerializer(serializers.Serializer):
    approve = serializers.BooleanField(default=True)
    note = serializers.CharField(required=False, allow_blank=True, default="")


class RunBatchSerializer(serializers.Serializer):
    notify_buyers = serializers.BooleanField(required=False, default=True)


class ReconLineResolveSerializer(serializers.Serializer):
    resolution = serializers.ChoiceField(choices=["timing", "fee", "manual_payment", "duplicate",
                                                  "write_off", "investigating", "other"])
    note = serializers.CharField(required=False, allow_blank=True, default="")


class ResolveRefundSerializer(serializers.Serializer):
    resolution = serializers.ChoiceField(choices=enums.RefundResolution.choices)
    new_number = serializers.CharField(required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")


class OwnerSweepSerializer(serializers.Serializer):
    amount = LenientDecimalField(max_digits=14, decimal_places=2)
    fee = LenientDecimalField(max_digits=14, decimal_places=2, required=False, default="8.00")


class CancelOrderSerializer(serializers.Serializer):
    reason = serializers.CharField(required=False, allow_blank=True, default="")
    to_wallet = serializers.BooleanField(required=False, default=False,
                                         help_text="Instant wallet credit instead (if Refunds > destination allows it).")


from .models import ReconciliationLine, ReconciliationRun, Settlement  # noqa: E402


class SettlementSerializer(serializers.ModelSerializer):
    class Meta:
        model = Settlement
        fields = ["id", "paystack_settlement_id", "amount", "fees_deducted",
                  "destination", "status", "settled_at", "note", "created_at"]


class SettlementInputSerializer(serializers.Serializer):
    paystack_settlement_id = serializers.CharField()
    amount = LenientDecimalField(max_digits=14, decimal_places=2)
    fees_deducted = LenientDecimalField(max_digits=14, decimal_places=2,
                                             required=False, default=0)
    settled_at = serializers.DateTimeField()
    destination = serializers.CharField(required=False, allow_blank=True,
                                        default="Paystack Balance")
    note = serializers.CharField(required=False, allow_blank=True, default="")


class ReconciliationLineSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReconciliationLine
        fields = ["id", "provider_ref", "matched_ref", "amount", "result",
                  "diff_amount", "phone", "ledger_label", "order_id", "refund_id",
                  "resolution", "resolution_note", "resolved_by", "resolved_at"]


class ReconciliationRunSerializer(serializers.ModelSerializer):
    lines = ReconciliationLineSerializer(many=True, read_only=True)

    class Meta:
        model = ReconciliationRun
        fields = ["id", "provider", "statement_date", "statement_lines", "matched",
                  "run_by", "accepted_at", "accepted_by", "lines", "created_at"]


class _StatementLineSerializer(serializers.Serializer):
    reference = serializers.CharField()
    amount = LenientDecimalField(max_digits=14, decimal_places=2)


class ReconcileInputSerializer(serializers.Serializer):
    provider = serializers.ChoiceField(
        choices=["paystack", "mtn_momo", "telecel_cash", "at_money"], default="paystack")
    statement_date = serializers.DateField()
    lines = _StatementLineSerializer(many=True)
