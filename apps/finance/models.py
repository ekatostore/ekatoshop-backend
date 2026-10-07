"""
Outbound money - transfers & refunds (Phase 7a).

Transfer is the outbound path (refund | owner_sweep). Suppliers are NOT paid
via Paystack - supplier payments come from the Stanbic bank (Cash-Holding) and
are recorded as SupplierPayment. Money reaches the bank via owner_sweep.
backed by Paystack Transfers from the balance. Refund is the pipeline
(queued -> processing -> completed/failed) with a working-day SLA. All rows are
written only by services; ledger postings accompany each state change.
"""
from django.conf import settings
from django.db import models

from apps.common.fields import EncryptedTextField
from apps.common.models import TimeStampedUUIDModel

from . import enums


class Transfer(TimeStampedUUIDModel):
    purpose = models.CharField(max_length=20, choices=enums.TransferPurpose.choices)
    paystack_transfer_code = models.CharField(max_length=64, unique=True, null=True, blank=True)
    recipient_code = EncryptedTextField(blank=True, default="")
    destination = models.CharField(max_length=8, choices=enums.TransferDestination.choices)
    # destination=original: the Paystack transaction this refund reverses
    source_payment = models.ForeignKey("orders.Payment", on_delete=models.PROTECT, null=True,
                                       blank=True, related_name="reversals")
    # one part of a refund split across several paying transactions
    split_refund = models.ForeignKey("finance.Refund", on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="parts")
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=12, choices=enums.TransferStatus.choices,
                              default=enums.TransferStatus.PENDING, db_index=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    idempotency_key = models.CharField(max_length=64, unique=True)
    reference = models.CharField(max_length=64, unique=True)
    initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    journal_entry = models.OneToOneField("ledger.JournalEntry", on_delete=models.PROTECT,
                                         null=True, blank=True, related_name="+")
    completed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.purpose}:{self.amount}:{self.status}"


class RefundBatch(TimeStampedUUIDModel):
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, default="processing")
    run_at = models.DateTimeField()

    def __str__(self):
        return f"batch:{self.count}:{self.total_amount}"


class Refund(TimeStampedUUIDModel):
    code = models.CharField(max_length=12, unique=True)
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="refunds")
    batch = models.ForeignKey(RefundBatch, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="refunds")
    transfer = models.ForeignKey(Transfer, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="refunds")
    amount = models.DecimalField(max_digits=14, decimal_places=2)          # whole-order only
    destination_method = models.CharField(max_length=20, blank=True)
    status = models.CharField(max_length=12, choices=enums.RefundStatus.choices,
                              default=enums.RefundStatus.QUEUED, db_index=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    resolution = models.CharField(max_length=16, choices=enums.RefundResolution.choices, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    sla_due_at = models.DateTimeField()
    escalated = models.BooleanField(default=False)
    completed_at = models.DateTimeField(null=True, blank=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    failure_code = models.CharField(max_length=30, blank=True)
    resolution_note = models.TextField(blank=True)
    notify_buyer = models.BooleanField(default=True)   # send refund.completed on payout
    # A manually entered payout number waits for Owner approval before use.
    pending_number = models.CharField(max_length=20, blank=True)
    # An Owner-approved MoMo number for THIS refund only (exception path); never the profile.
    payout_number = models.CharField(max_length=20, blank=True)
    # Not sent automatically (over the instant limit, or a risk rule): Ops approves by
    # processing it - the batch and the instant worker skip it.
    held_for_review = models.BooleanField(default=False, db_index=True)
    review_reason = models.CharField(max_length=200, blank=True)
    pending_number_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                          null=True, blank=True, related_name="+")

    class Meta(TimeStampedUUIDModel.Meta):
        indexes = [models.Index(fields=["status", "sla_due_at"])]

    def __str__(self):
        return f"{self.code}:{self.status}"


class FeePosting(TimeStampedUUIDModel):
    """Idempotency record: one Paystack collection fee recognised per payment."""

    payment_id = models.UUIDField(unique=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    journal_entry = models.OneToOneField("ledger.JournalEntry", on_delete=models.PROTECT,
                                         related_name="+")

    def __str__(self):
        return f"fee:{self.payment_id}:{self.amount}"


class Settlement(TimeStampedUUIDModel):
    """
    Audit record of a Paystack balance/settlement event. Under Manual Payouts
    the cash postings happen via fee recognition (FeePosting) and owner sweeps
    (Transfer), so this row is a pure audit trail - it carries no posting to
    avoid double-counting.
    """

    paystack_settlement_id = models.CharField(max_length=64, unique=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    fees_deducted = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    destination = models.CharField(max_length=40, default="Paystack Balance")
    status = models.CharField(max_length=16, default="settled")
    settled_at = models.DateTimeField()
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    note = models.CharField(max_length=255, blank=True)

    def __str__(self):
        return f"settlement:{self.paystack_settlement_id}:{self.amount}"


class ReconciliationRun(TimeStampedUUIDModel):
    provider = models.CharField(max_length=20, default="paystack")
    statement_date = models.DateField()
    statement_lines = models.PositiveIntegerField(default=0)
    matched = models.PositiveIntegerField(default=0)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    run_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                               related_name="+")

    def __str__(self):
        return f"recon:{self.provider}:{self.statement_date}"


class ReconciliationLine(TimeStampedUUIDModel):
    run = models.ForeignKey(ReconciliationRun, on_delete=models.CASCADE, related_name="lines")
    provider_ref = models.CharField(max_length=64, blank=True)
    matched_ref = models.CharField(max_length=64, blank=True)   # our reference, if found
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    result = models.CharField(max_length=24, choices=enums.ReconResult.choices)
    diff_amount = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    resolution = models.CharField(max_length=40, blank=True)
    resolution_note = models.TextField(blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="+")
    phone = models.CharField(max_length=20, blank=True)
    ledger_label = models.CharField(max_length=160, blank=True)
    order_id = models.UUIDField(null=True, blank=True)
    refund_id = models.UUIDField(null=True, blank=True)

    def __str__(self):
        return f"{self.result}:{self.provider_ref or self.matched_ref}"


class MoneyApproval(TimeStampedUUIDModel):
    """Two-person rule: a money action at or above Refunds > second approver from waits
    here until a DIFFERENT staff member with approval rights approves it."""

    KINDS = [("manual_payment", "Recorded payment"), ("refund", "Refund"), ("store_credit", "Refund to store credit")]
    STATUSES = [("pending", "Pending"), ("approved", "Approved"), ("rejected", "Rejected")]

    kind = models.CharField(max_length=16, choices=KINDS)
    target_id = models.UUIDField(db_index=True)                 # order (payment) or refund
    target_ref = models.CharField(max_length=32)                # its code, for people
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    payload = models.JSONField(default=dict, blank=True)        # what to do once approved
    status = models.CharField(max_length=10, choices=STATUSES, default="pending", db_index=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=500, blank=True)


class PaystackDispute(TimeStampedUUIDModel):
    """A chargeback / dispute Paystack told us about (charge.dispute.* webhooks)."""

    paystack_id = models.CharField(max_length=64, unique=True)
    payment = models.ForeignKey("orders.Payment", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="disputes")
    order = models.ForeignKey("orders.Order", on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="disputes")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(max_length=40, blank=True)          # Paystack's status
    category = models.CharField(max_length=40, blank=True)        # e.g. chargeback, fraud
    resolution = models.CharField(max_length=60, blank=True)
    respond_by = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    raw = models.JSONField(default=dict, blank=True)
