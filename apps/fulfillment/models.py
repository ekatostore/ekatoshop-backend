"""
Fulfillment - purchase orders & supplier payments (Phase 6a).

A campaign that reaches MOQ issues exactly one PurchaseOrder via the release
saga (services.release_and_issue_po). Supplier payments post to the ledger
(paid from the Stanbic bank, never Paystack) and advance the PO. Shipments
(Phase 6b) reference POs many-to-many.
"""
from django.conf import settings
from django.db import models

from apps.common.models import TimeStampedUUIDModel

from . import enums


class PurchaseOrder(TimeStampedUUIDModel):
    code = models.CharField(max_length=12, unique=True)
    supplier = models.ForeignKey("catalog.Supplier", on_delete=models.PROTECT,
                                 related_name="purchase_orders")
    # null => restock / manual PO with no campaign (supported later)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="purchase_orders")
    stage = models.CharField(max_length=20, choices=enums.POStage.choices,
                             default=enums.POStage.ISSUED, db_index=True)
    units = models.PositiveIntegerField()
    total_cny = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    total_ghs = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    fx_rate = models.ForeignKey("campaigns.FxRate", on_delete=models.PROTECT,
                                null=True, blank=True, related_name="purchase_orders")
    deposit_pct = models.DecimalField(max_digits=5, decimal_places=2, default=30)
    payment_terms = models.CharField(max_length=60, blank=True)
    incoterm = models.CharField(max_length=64, blank=True)   # code + named place, e.g. "FOB Guangzhou", "CIF Tema"
    required_ship_date = models.DateField(null=True, blank=True)
    eta = models.DateField(null=True, blank=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                  related_name="purchase_orders_issued")
    issued_at = models.DateTimeField()
    deposit_sent_at = models.DateTimeField(null=True, blank=True)
    deposit_confirmed_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)          # emailed to supplier
    sent_to = models.CharField(max_length=254, blank=True)
    # Freight + duty accrued (estimated) at release; trued up by ShipmentCost bills.
    freight_est_ghs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    duty_est_ghs = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [
            # one campaign-issued PO per campaign (idempotency backstop for the saga)
            models.UniqueConstraint(fields=["campaign"], name="uniq_po_per_campaign",
                                    condition=models.Q(campaign__isnull=False)),
        ]

    def __str__(self):
        return self.code


class PurchaseOrderLine(TimeStampedUUIDModel):
    po = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT,
                                null=True, blank=True, related_name="+")
    description = models.CharField(max_length=255, blank=True)
    unit_cost_cny = models.DecimalField(max_digits=14, decimal_places=2)
    quantity = models.PositiveIntegerField()
    amount_cny = models.DecimalField(max_digits=14, decimal_places=2)

    def __str__(self):
        return f"{self.po.code}:{self.description or self.product_id}"


class SupplierPayment(TimeStampedUUIDModel):
    po = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="payments")
    kind = models.CharField(max_length=10, choices=enums.SupplierPaymentKind.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    currency = models.CharField(max_length=3, default="GHS")
    amount_cny = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    method = models.CharField(max_length=20, blank=True)   # bank_wire / alipay / wechat / cash / other
    bank_ref = models.CharField(max_length=40, blank=True)
    wire_confirmation_url = models.URLField(max_length=500, blank=True)
    journal_entry = models.OneToOneField("ledger.JournalEntry", on_delete=models.PROTECT,
                                         null=True, blank=True, related_name="+")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                     related_name="supplier_payments")
    paid_at = models.DateTimeField()

    def __str__(self):
        return f"{self.po.code}:{self.kind}:{self.amount}"


class Shipment(TimeStampedUUIDModel):
    """A container/batch. Carries one or more POs (and thus campaigns) via
    ShipmentLine (M:N). A single stage change fans out to every order in it."""

    code = models.CharField(max_length=16, unique=True)  # BL-xxxx / AWB-xxxx
    mode = models.CharField(max_length=4, choices=enums.ShipMode.choices)
    route_origin = models.CharField(max_length=60, blank=True)
    route_destination = models.CharField(max_length=60, blank=True)
    current_stage = models.CharField(max_length=20, choices=enums.ShipStage.choices,
                                     default=enums.ShipStage.DISPATCHED, db_index=True)
    units = models.PositiveIntegerField(default=0)
    order_count = models.PositiveIntegerField(default=0)
    eta = models.DateField(null=True, blank=True)
    exception_flag = models.BooleanField(default=False)
    exception_note = models.CharField(max_length=255, blank=True)
    warehouse_location = models.CharField(max_length=60, blank=True)   # e.g. "Spintex"
    buyer_note = models.TextField(blank=True)    # shown to buyers ("Duty paid 14 Sep…")
    delay_note = models.TextField(blank=True)    # shown to buyers when late
    stage_estimates = models.JSONField(default=dict, blank=True)       # {stage: "YYYY-MM-DD"}
    freight_trued_up_ghs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    duty_trued_up_ghs = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    def __str__(self):
        return self.code


class ShipmentLine(TimeStampedUUIDModel):
    """Manifest row: a PO's units allocated to a container. Enables PO<->Shipment
    M:N and mixed-campaign containers. Short-ship is checked here, per PO."""

    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE, related_name="lines")
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT,
                                       related_name="shipment_lines")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="shipment_lines")
    units = models.PositiveIntegerField()
    units_received = models.PositiveIntegerField(null=True, blank=True)
    discrepancy_note = models.CharField(max_length=255, blank=True)

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [
            models.UniqueConstraint(fields=["shipment", "purchase_order"],
                                    name="uniq_shipment_po"),
        ]

    def __str__(self):
        return f"{self.shipment.code}:{self.purchase_order.code}"


class ShipmentEvent(TimeStampedUUIDModel):
    """Immutable stage history / bulk-change audit."""

    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="events")
    from_stage = models.CharField(max_length=20, blank=True)
    to_stage = models.CharField(max_length=20)
    stage_date = models.DateField()
    new_eta = models.CharField(max_length=40, blank=True)
    affected_order_count = models.PositiveIntegerField(default=0)
    notified_count = models.PositiveIntegerField(default=0)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name="+")
    note = models.TextField(blank=True)

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("created_at",)

    def __str__(self):
        return f"{self.shipment.code}:{self.to_stage}"


class LastMileBooking(TimeStampedUUIDModel):
    shipment = models.ForeignKey(Shipment, on_delete=models.CASCADE,
                                 related_name="last_mile_bookings")
    order = models.ForeignKey("orders.Order", on_delete=models.SET_NULL,
                              null=True, blank=True, related_name="+")
    courier = models.CharField(max_length=80)
    window = models.CharField(max_length=60, blank=True)
    photo_proof_required = models.BooleanField(default=False)
    pickup_start = models.DateTimeField(null=True, blank=True)
    pickup_end = models.DateTimeField(null=True, blank=True)
    quoted_cost = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    booked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                  related_name="+")

    def __str__(self):
        return f"{self.shipment.code}:{self.courier}"


class Courier(TimeStampedUUIDModel):
    """Last-mile courier directory for the Book last-mile picker."""

    name = models.CharField(max_length=80, unique=True)
    contracted = models.BooleanField(default=False)
    phone = models.CharField(max_length=20, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("-contracted", "name")

    def __str__(self):
        return self.name


class ShipmentCost(TimeStampedUUIDModel):
    """An actual freight / duty bill for a shipment. Recording one clears the
    accrual and trues up the estimate posted at release."""

    KINDS = (("freight", "Freight"), ("duty", "Import duty & clearing"))

    shipment = models.ForeignKey(Shipment, on_delete=models.PROTECT, related_name="costs")
    kind = models.CharField(max_length=10, choices=KINDS)
    amount_ghs = models.DecimalField(max_digits=14, decimal_places=2)
    vendor = models.CharField(max_length=120, blank=True)
    reference = models.CharField(max_length=64, blank=True)
    paid_at = models.DateTimeField()
    note = models.TextField(blank=True)
    variance_ghs = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                    related_name="+")

    def __str__(self):
        return f"{self.shipment_id}:{self.kind}:{self.amount_ghs}"
