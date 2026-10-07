"""
Orders, payments & escrow (Phase 5).

An order is one campaign commitment (decision #1). Money is held in escrow via
double-entry postings (not a physical hold): escrow_state is a projection of the
ledger. committed_units on the campaign is incremented race-safely only when a
payment is confirmed. Payments are idempotent (unique idempotency_key + Paystack
reference); webhook events are deduped.
"""

from django.conf import settings
from django.db import models

from apps.common.fields import EncryptedTextField
from apps.common.models import TimeStampedUUIDModel

from . import enums


class Order(TimeStampedUUIDModel):
    code = models.CharField(max_length=14, unique=True)
    customer = models.ForeignKey("accounts.Customer", on_delete=models.PROTECT,
                                 related_name="orders")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.PROTECT,
                                 related_name="orders")
    chosen_tier = models.ForeignKey("campaigns.CampaignTier", on_delete=models.PROTECT,
                                    related_name="orders")
    shipment_id = models.UUIDField(null=True, blank=True)  # set in Phase 6 (batch link)

    @property
    def shipment(self):
        """The Shipment for shipment_id (a plain UUID, not a FK), cached per instance."""
        if not self.shipment_id:
            return None
        cached = getattr(self, "_shipment_cache", None)
        if cached is None or cached.id != self.shipment_id:
            from apps.fulfillment.models import Shipment
            cached = Shipment.objects.filter(id=self.shipment_id).first()
            self._shipment_cache = cached
        return cached

    quantity = models.PositiveIntegerField()
    unit_price_locked = models.DecimalField(max_digits=14, decimal_places=2)
    delivery_fee = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    vat_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    wallet_applied = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2)

    status = models.CharField(max_length=16, choices=enums.OrderStatus.choices,
                              default=enums.OrderStatus.AWAITING_MOQ, db_index=True)
    escrow_state = models.CharField(max_length=10, choices=enums.EscrowState.choices,
                                    default=enums.EscrowState.PENDING, db_index=True)
    is_held = models.BooleanField(default=False)
    hold_reason = models.CharField(max_length=255, blank=True)
    hold_reason_code = models.CharField(max_length=40, blank=True)
    # The tier price quoted at order creation holds until then (card/MoMo 30 min,
    # bank transfer: the transfer account's expiry). Pay-again needs it valid.
    price_held_until = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)   # starts the damage-report window
    # Proof of delivery (HANDOVER_CODE_REQUIRED): when the shipment arrives the order is
    # ready for handover with a 6-digit code only the buyer has; staff enter it to deliver.
    handover_code = models.CharField(max_length=6, blank=True)
    ready_for_handover_at = models.DateTimeField(null=True, blank=True)
    handed_over_at = models.DateTimeField(null=True, blank=True)
    handed_over_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
                                       blank=True, related_name="+")
    handover_attempts = models.PositiveSmallIntegerField(default=0)
    # "Undo cancel": a buyer's cancellation waits CANCEL_UNDO_MINUTES before it happens.
    cancel_requested_at = models.DateTimeField(null=True, blank=True, db_index=True)
    cancel_request_reason = models.CharField(max_length=1000, blank=True)
    cancel_request_to_wallet = models.BooleanField(default=False)
    # A pricier delivery address waiting for its fee difference to be paid.
    pending_ship_to = models.JSONField(default=dict, blank=True)
    pending_delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, null=True,
                                               blank=True)
    pending_wallet_part = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    pending_ship_to_expires_at = models.DateTimeField(null=True, blank=True)
    # Attribution sent by the app at checkout (or set for staff-placed orders).
    source = models.CharField(max_length=16, blank=True, db_index=True)   # whatsapp/sms/organic/referral/staff
    device = models.CharField(max_length=10, blank=True, db_index=True)   # android/ios/web
    placed_via = models.CharField(max_length=16, choices=enums.PlacedVia.choices,
                                  default=enums.PlacedVia.CUSTOMER)
    ship_to_snapshot = models.JSONField(default=dict, blank=True)
    cancel_reason = models.CharField(max_length=30, choices=enums.CancelReason.choices, blank=True)
    client_request_key = models.CharField(max_length=64, blank=True, default="")  # idempotency

    class Meta(TimeStampedUUIDModel.Meta):
        indexes = [models.Index(fields=["campaign", "status"])]
        constraints = [
            models.UniqueConstraint(
                fields=["customer", "client_request_key"],
                condition=models.Q(client_request_key__gt=""),
                name="uniq_customer_idempotency_key"),
        ]

    def __str__(self):
        return self.code


class OrderItem(TimeStampedUUIDModel):
    """Single line today = the campaign product; kept for extensibility."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey("catalog.Product", on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)


class OrderEvent(TimeStampedUUIDModel):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="events")
    type = models.CharField(max_length=40)
    description = models.TextField(blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name="+")

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("created_at",)

    def __str__(self):
        return f"{self.order.code}:{self.type}"


class Payment(TimeStampedUUIDModel):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    channel = models.CharField(max_length=16, choices=enums.PaymentChannel.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    gateway_fee = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)

    paystack_reference = models.CharField(max_length=64, unique=True, null=True, blank=True)
    paystack_access_code = models.CharField(max_length=64, blank=True)
    authorization_code = EncryptedTextField(blank=True, default="")  # reusable token, no PAN

    status = models.CharField(max_length=12, choices=enums.PaymentStatus.choices,
                              default=enums.PaymentStatus.PENDING, db_index=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    attempt_no = models.PositiveSmallIntegerField(default=1)
    tier_hold_expires_at = models.DateTimeField(null=True, blank=True)  # bank 2h hold (Phase 7)
    is_manual = models.BooleanField(default=False)
    collected_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    idempotency_key = models.CharField(max_length=64, unique=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    # What the buyer actually paid with, as reported by Paystack / the collector.
    provider = models.CharField(max_length=40, blank=True)             # "MTN MoMo", "Visa"
    provider_reference = models.CharField(max_length=64, blank=True, db_index=True)
    card_last4 = models.CharField(max_length=4, blank=True)
    # > 0 on a top-up payment from change-quantity: units added once it succeeds.
    quantity_delta = models.PositiveIntegerField(default=0)
    # Charge-API attempt state (in-app MoMo prompt, saved card, bank transfer)
    method = models.CharField(max_length=12, blank=True)       # card|momo|transfer|saved_card
    charge_status = models.CharField(max_length=20, blank=True)  # pay_offline|send_otp|pending_bank_transfer|…
    display_text = models.CharField(max_length=255, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    transfer_details = models.JSONField(default=dict, blank=True)
    payer_phone = models.CharField(max_length=20, blank=True)    # the MoMo number that paid
    # order: the order itself · quantity: a quantity increase · delivery: a
    # delivery-fee difference after an address change (never a "duplicate")
    purpose = models.CharField(max_length=10, default="order")

    def __str__(self):
        return f"{self.order.code}:{self.status}"


class PaystackWebhookEvent(TimeStampedUUIDModel):
    """Deduped, signature-verified inbound events."""

    paystack_event_id = models.CharField(max_length=80, unique=True)
    event_type = models.CharField(max_length=60)
    signature_valid = models.BooleanField(default=False)
    payload = models.JSONField(default=dict)
    related_payment = models.ForeignKey(Payment, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name="webhook_events")
    processed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.event_type}:{self.paystack_event_id}"


class SavedCard(TimeStampedUUIDModel):
    """A buyer's reusable Paystack card authorisation. The authorisation code is
    encrypted and never leaves the server."""

    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="saved_cards")
    authorization_code = EncryptedTextField()
    signature = models.CharField(max_length=64)          # Paystack card fingerprint
    brand = models.CharField(max_length=20, blank=True)
    last4 = models.CharField(max_length=4, blank=True)
    exp_month = models.CharField(max_length=2, blank=True)
    exp_year = models.CharField(max_length=4, blank=True)
    bank = models.CharField(max_length=80, blank=True)
    email = models.EmailField(blank=True)               # Paystack ties an authorisation to it
    is_default = models.BooleanField(default=False)

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [models.UniqueConstraint(fields=["customer", "signature"],
                                               name="uniq_saved_card_signature")]



class SavedMomo(TimeStampedUUIDModel):
    """A MoMo wallet the buyer proved is theirs with a ₵1 prompt (refunded)."""

    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="saved_momo")
    phone = models.CharField(max_length=20)
    provider = models.CharField(max_length=4)                   # mtn | vod | atl
    account_name = models.CharField(max_length=120, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    is_default = models.BooleanField(default=False)

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [models.UniqueConstraint(fields=["customer", "phone"],
                                               name="uniq_saved_momo_phone")]


class MethodVerification(TimeStampedUUIDModel):
    """A ₵1 charge proving a card or MoMo wallet; refunded once it succeeds."""

    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="method_verifications")
    kind = models.CharField(max_length=6)                       # momo | card
    reference = models.CharField(max_length=64, unique=True)    # vfy_…
    saved_momo = models.ForeignKey(SavedMomo, on_delete=models.CASCADE, null=True, blank=True,
                                   related_name="verifications")
    status = models.CharField(max_length=12, default="pending")  # pending|success|failed
    charge_status = models.CharField(max_length=20, blank=True)
    display_text = models.CharField(max_length=255, blank=True)
    access_code = models.CharField(max_length=80, blank=True)
    refunded = models.BooleanField(default=False)
    failure_reason = models.CharField(max_length=255, blank=True)
