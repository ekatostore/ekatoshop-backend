from django.db import models


class OrderStatus(models.TextChoices):
    AWAITING_MOQ = "awaiting_moq", "Awaiting MOQ"
    ORDERED = "ordered", "Ordered"
    IN_TRANSIT = "in_transit", "In transit"
    DELIVERED = "delivered", "Delivered"
    CANCELLED = "cancelled", "Cancelled"


class EscrowState(models.TextChoices):
    PENDING = "pending", "Pending payment"
    HELD = "held", "Held"
    RELEASED = "released", "Released"
    REFUNDED = "refunded", "Refunded"


class PlacedVia(models.TextChoices):
    CUSTOMER = "customer", "Customer"
    STAFF_WHATSAPP = "staff_whatsapp", "Staff (WhatsApp)"
    WALK_IN = "walk_in", "Walk-in"


class PaymentChannel(models.TextChoices):
    MOBILE_MONEY = "mobile_money", "Mobile money"
    BANK = "bank", "Bank transfer"
    CARD_HOSTED = "card_hosted", "Card (Paystack-hosted)"
    WALLET = "wallet", "Wallet credit"
    CASH = "cash", "Cash (collected by staff)"


class PaymentStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    CONFIRMING = "confirming", "Confirming"
    SUCCEEDED = "succeeded", "Succeeded"
    FAILED = "failed", "Failed"
    ABANDONED = "abandoned", "Abandoned (superseded or expired)"


class CancelReason(models.TextChoices):
    TAKING_TOO_LONG = "taking_too_long", "Taking too long"
    CHEAPER = "cheaper", "Found it cheaper"
    NEED_MONEY = "need_money", "Need the money"
    CHANGED_MIND = "changed_mind", "Changed my mind"
