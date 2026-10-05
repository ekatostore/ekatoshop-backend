from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.common.drf_fields import LenientDecimalField
from apps.notifications.enums import Channel as CommsChannel   # labelled: matches CommsChannelEnum in the API docs
from . import enums
from .models import PurchaseOrder, PurchaseOrderLine, SupplierPayment


class PurchaseOrderLineSerializer(serializers.ModelSerializer):
    product_title = serializers.CharField(source="product.title", read_only=True)
    product_sku = serializers.CharField(source="product.sku_code", read_only=True)

    class Meta:
        model = PurchaseOrderLine
        fields = ["id", "product", "product_title", "product_sku", "description",
                  "unit_cost_cny", "quantity", "amount_cny"]


class SupplierPaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupplierPayment
        fields = ["id", "kind", "amount", "currency", "amount_cny", "method", "bank_ref",
                  "wire_confirmation_url", "confirmed_by", "paid_at", "created_at"]


class PurchaseOrderSerializer(serializers.ModelSerializer):
    lines = PurchaseOrderLineSerializer(many=True, read_only=True)
    payments = SupplierPaymentSerializer(many=True, read_only=True)
    supplier_name = serializers.CharField(source="supplier.company_name", read_only=True)
    campaign_code = serializers.CharField(source="campaign.code", read_only=True)
    campaign_title = serializers.CharField(source="campaign.title", read_only=True)
    shipment_code = serializers.SerializerMethodField()
    shipment_id = serializers.SerializerMethodField()
    deposit_due_cny = serializers.SerializerMethodField()
    overdue = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrder
        fields = ["id", "code", "supplier", "supplier_name",
                  "campaign", "campaign_code", "campaign_title", "stage", "units",
                  "total_cny", "total_ghs", "fx_rate", "deposit_pct", "deposit_due_cny",
                  "payment_terms", "incoterm", "required_ship_date", "eta", "overdue",
                  "issued_by", "issued_at", "deposit_sent_at", "deposit_confirmed_at",
                  "received_at", "sent_at", "sent_to", "shipment_id", "shipment_code",
                  "freight_est_ghs", "duty_est_ghs", "lines", "payments", "created_at"]

    def _first_line(self, obj):
        lines = list(obj.shipment_lines.all())
        return lines[0] if lines else None

    @extend_schema_field(OpenApiTypes.STR)
    def get_shipment_code(self, obj):
        ln = self._first_line(obj)
        return ln.shipment.code if ln else None

    @extend_schema_field(OpenApiTypes.UUID)
    def get_shipment_id(self, obj):
        ln = self._first_line(obj)
        return str(ln.shipment_id) if ln else None

    @extend_schema_field(OpenApiTypes.DECIMAL)
    def get_deposit_due_cny(self, obj):
        from .services import po_deposit_due_cny
        v = po_deposit_due_cny(obj)
        return None if v is None else str(v)

    @extend_schema_field(OpenApiTypes.BOOL)
    def get_overdue(self, obj):
        from django.utils import timezone
        return bool(obj.eta and obj.eta < timezone.now().date()
                    and obj.stage not in ("shipped", "received"))


class ManualPOLineSerializer(serializers.Serializer):
    product = serializers.UUIDField(required=False, allow_null=True, default=None)
    description = serializers.CharField(required=False, allow_blank=True, default="",
                                        max_length=255)
    unit_cost_cny = LenientDecimalField(max_digits=14, decimal_places=2, required=False,
                                             allow_null=True, default=None,
                                             help_text="Defaults to the product's supplier cost.")
    quantity = serializers.IntegerField(min_value=1)


class ManualPOSerializer(serializers.Serializer):
    supplier = serializers.UUIDField()
    campaign = serializers.UUIDField(required=False, allow_null=True, default=None)
    lines = ManualPOLineSerializer(many=True, min_length=1)
    deposit_pct = LenientDecimalField(max_digits=5, decimal_places=2, required=False,
                                           allow_null=True, default=None)
    incoterm = serializers.CharField(required=False, allow_null=True, default=None, max_length=64)
    payment_terms = serializers.CharField(required=False, allow_null=True, default=None,
                                          max_length=60)
    required_ship_date = serializers.DateField(required=False, allow_null=True, default=None)
    eta = serializers.DateField(required=False, allow_null=True, default=None)
    fx_rate = serializers.UUIDField(required=False, allow_null=True, default=None)


class SendPOSerializer(serializers.Serializer):
    to = serializers.EmailField(required=False, allow_blank=True, default="",
                                help_text="Defaults to the supplier's email.")
    message = serializers.CharField(required=False, allow_blank=True, default="")


class IssuePOSerializer(serializers.Serializer):
    campaign_id = serializers.UUIDField()
    allow_below_moq = serializers.BooleanField(required=False, default=False)
    notify_buyers = serializers.BooleanField(
        required=False, default=True,
        help_text="Send moq_reached_v2 (SMS + push) to the campaign's buyers.")


class POPreviewLineSerializer(serializers.Serializer):
    description = serializers.CharField()
    units = serializers.IntegerField()
    unit_cost_cny = serializers.CharField()
    amount_cny = serializers.CharField()


class POPreviewResponse(serializers.Serializer):
    campaign_id = serializers.UUIDField()
    next_po_code = serializers.CharField()
    po_already_issued = serializers.BooleanField()
    orders_count = serializers.IntegerField()
    units = serializers.IntegerField()
    lines = POPreviewLineSerializer(many=True)
    cost_split = serializers.BooleanField(
        help_text="True when supplier cost and freight + duty are known separately.")
    goods_ghs = serializers.CharField()
    freight_duty_est_ghs = serializers.CharField(allow_null=True)
    po_total_ghs = serializers.CharField()
    funds_to_release_ghs = serializers.CharField()
    vat_ghs = serializers.CharField()
    delivery_income_ghs = serializers.CharField()
    gross_margin_ghs = serializers.CharField()
    gross_margin_pct = serializers.CharField(allow_null=True)


class AdvancePOStageSerializer(serializers.Serializer):
    to_stage = serializers.ChoiceField(choices=enums.POStage.choices)


class SupplierPaymentInputSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=enums.SupplierPaymentKind.choices)
    amount = LenientDecimalField(max_digits=14, decimal_places=2, required=False,
                                      allow_null=True, default=None, help_text="GHS")
    amount_cny = LenientDecimalField(max_digits=14, decimal_places=2, required=False,
                                          allow_null=True, default=None,
                                          help_text="Converted at the PO rate if amount is omitted.")
    method = serializers.ChoiceField(choices=["bank_wire", "alipay", "wechat", "cash", "other"],
                                     required=False, allow_blank=True, default="")
    bank_ref = serializers.CharField(required=False, allow_blank=True, default="")
    wire_confirmation_url = serializers.URLField(required=False, allow_blank=True, default="")


from .models import LastMileBooking, Shipment, ShipmentEvent, ShipmentLine  # noqa: E402


class ShipmentLineSerializer(serializers.ModelSerializer):
    po_code = serializers.CharField(source="purchase_order.code", read_only=True)
    campaign_code = serializers.CharField(source="campaign.code", read_only=True)
    campaign_title = serializers.CharField(source="campaign.title", read_only=True)

    class Meta:
        model = ShipmentLine
        fields = ["id", "purchase_order", "po_code", "campaign",
                  "campaign_code", "campaign_title", "units",
                  "units_received", "discrepancy_note"]


class ShipmentEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = ShipmentEvent
        fields = ["id", "from_stage", "to_stage", "stage_date", "new_eta",
                  "affected_order_count", "notified_count", "actor", "note", "created_at"]


class LastMileBookingSerializer(serializers.ModelSerializer):
    class Meta:
        model = LastMileBooking
        fields = ["id", "shipment", "order", "courier", "window", "pickup_start",
                  "pickup_end", "quoted_cost", "photo_proof_required", "booked_by",
                  "created_at"]


class ShipmentCostSerializer(serializers.ModelSerializer):
    class Meta:
        from .models import ShipmentCost
        model = ShipmentCost
        fields = ["id", "kind", "amount_ghs", "vendor", "reference", "paid_at", "note",
                  "variance_ghs", "recorded_by", "created_at"]
        read_only_fields = ["id", "variance_ghs", "recorded_by", "created_at"]


class ShipmentSerializer(serializers.ModelSerializer):
    lines = ShipmentLineSerializer(many=True, read_only=True)
    events = ShipmentEventSerializer(many=True, read_only=True)
    costs = ShipmentCostSerializer(many=True, read_only=True)
    supplier_name = serializers.SerializerMethodField()
    delivered_order_count = serializers.IntegerField(read_only=True, default=0)
    cost_summary = serializers.SerializerMethodField()

    class Meta:
        model = Shipment
        fields = ["id", "code", "mode", "route_origin", "route_destination",
                  "current_stage", "units", "order_count", "delivered_order_count", "eta",
                  "stage_estimates", "warehouse_location", "supplier_name",
                  "exception_flag", "exception_note", "cost_summary", "costs",
                  "lines", "events", "created_at"]

    @extend_schema_field(OpenApiTypes.STR)
    def get_supplier_name(self, obj):
        names = []
        for ln in obj.lines.all():
            n = ln.purchase_order.supplier.company_name
            if n not in names:
                names.append(n)
        return ", ".join(names) or None

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_cost_summary(self, obj):
        from decimal import Decimal
        pos = {ln.purchase_order_id: ln.purchase_order for ln in obj.lines.all()}.values()
        out = {}
        for kind in ("freight", "duty"):
            est = sum((getattr(p, f"{kind}_est_ghs") for p in pos), Decimal("0"))
            actual = sum((c.amount_ghs for c in obj.costs.all() if c.kind == kind), Decimal("0"))
            out[kind] = {"estimated_ghs": f"{est:.2f}", "actual_ghs": f"{actual:.2f}",
                         "trued_up_ghs": str(getattr(obj, f"{kind}_trued_up_ghs"))}
        return out


class ShipmentCostInputSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["freight", "duty"])
    amount_ghs = LenientDecimalField(max_digits=14, decimal_places=2)
    vendor = serializers.CharField(required=False, allow_blank=True, default="", max_length=120)
    reference = serializers.CharField(required=False, allow_blank=True, default="",
                                      max_length=64)
    paid_at = serializers.DateTimeField(required=False, allow_null=True, default=None)
    note = serializers.CharField(required=False, allow_blank=True, default="")
    final = serializers.BooleanField(
        required=False, default=True,
        help_text="True: true up this kind's expense to the bills recorded so far.")


class StageEstimatesSerializer(serializers.Serializer):
    estimates = serializers.DictField(child=serializers.CharField(allow_blank=True,
                                                                  allow_null=True))


class TrackingRowSerializer(serializers.Serializer):
    code = serializers.CharField()
    stage = serializers.CharField(required=False, allow_blank=True, default="")
    stage_date = serializers.CharField(required=False, allow_blank=True, default="")
    new_eta = serializers.CharField(required=False, allow_blank=True, default="")
    eta = serializers.CharField(required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")


class ImportTrackingSerializer(serializers.Serializer):
    rows = TrackingRowSerializer(many=True, required=False)
    notify_channels = serializers.ListField(
        child=serializers.ChoiceField(choices=CommsChannel.choices),
        required=False, allow_null=True, default=None, allow_empty=True)


class CreateShipmentSerializer(serializers.Serializer):
    mode = serializers.ChoiceField(choices=enums.ShipMode.choices)
    route_origin = serializers.CharField(required=False, allow_blank=True, default="")
    route_destination = serializers.CharField(required=False, allow_blank=True, default="")
    po_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1)
    code = serializers.CharField(required=False, allow_blank=True, default="")
    eta = serializers.DateField(required=False, allow_null=True)
    warehouse_location = serializers.CharField(required=False, allow_blank=True, default="",
                                               max_length=60)


class AdvanceStageSerializer(serializers.Serializer):
    to_stage = serializers.ChoiceField(choices=enums.ShipStage.choices)
    stage_date = serializers.DateField(required=False, allow_null=True)
    new_eta = serializers.CharField(required=False, allow_blank=True, default="")
    note = serializers.CharField(required=False, allow_blank=True, default="")
    warehouse_location = serializers.CharField(required=False, allow_blank=True, default="",
                                               max_length=60)
    notify_channels = serializers.ListField(
        child=serializers.ChoiceField(choices=CommsChannel.choices),
        required=False, allow_null=True, default=None, allow_empty=True,
        help_text="Omit: the stage template's channels. []: don't message buyers.")


class ReceiveLineSerializer(serializers.Serializer):
    units_received = serializers.IntegerField(min_value=0)
    note = serializers.CharField(required=False, allow_blank=True, default="")


class ExceptionSerializer(serializers.Serializer):
    flagged = serializers.BooleanField()
    note = serializers.CharField(required=False, allow_blank=True, default="")


class LastMileSerializer(serializers.Serializer):
    courier = serializers.CharField(max_length=80)
    window = serializers.CharField(required=False, allow_blank=True, default="", max_length=60)
    pickup_window = serializers.CharField(
        required=False, allow_blank=True, default="",
        help_text="ISO 8601 range 'start/end', e.g. 2026-10-02T09:00:00Z/2026-10-02T12:00:00Z")
    quoted_cost = LenientDecimalField(max_digits=14, decimal_places=2, required=False,
                                           allow_null=True, default=None)
    photo_proof_required = serializers.BooleanField(required=False, default=False)
    notify_buyers = serializers.BooleanField(required=False, default=False)
    order_id = serializers.UUIDField(required=False, allow_null=True)
    order_ids = serializers.ListField(child=serializers.UUIDField(), required=False,
                                      default=list, help_text="Partial run: only these orders.")


class LastMileResponseSerializer(serializers.Serializer):
    id = serializers.UUIDField()
    courier = serializers.CharField()
    booking_ids = serializers.ListField(child=serializers.UUIDField())


from .models import Courier  # noqa: E402


class CourierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Courier
        fields = ["id", "name", "contracted", "phone", "is_active"]
        read_only_fields = ["id"]
