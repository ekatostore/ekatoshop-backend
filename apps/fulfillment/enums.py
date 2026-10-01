from django.db import models


class POStage(models.TextChoices):
    ISSUED = "issued", "Issued"
    DEPOSIT_SENT = "deposit_sent", "Deposit sent"
    DEPOSIT_CONFIRMED = "deposit_confirmed", "Deposit confirmed"
    IN_PRODUCTION = "in_production", "In production"
    SHIPPED = "shipped", "Shipped"
    RECEIVED = "received", "Received"


class SupplierPaymentKind(models.TextChoices):
    DEPOSIT = "deposit", "Deposit"
    BALANCE = "balance", "Balance"


class ShipMode(models.TextChoices):
    SEA = "sea", "Sea"
    AIR = "air", "Air"


class ShipStage(models.TextChoices):
    DISPATCHED = "dispatched", "Supplier dispatch"
    IN_TRANSIT = "in_transit", "In transit"
    CUSTOMS = "customs", "Customs clearance"
    WAREHOUSE = "warehouse", "Warehouse"
    OUT_FOR_DELIVERY = "out_for_delivery", "Out for delivery"
    DELIVERED = "delivered", "Delivered"
