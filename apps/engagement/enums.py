from django.db import models


class ReferralStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    GRANTED = "granted", "Granted"
    VOID = "void", "Void"


class ProductRequestStatus(models.TextChoices):
    OPEN = "open", "Open"
    GAUGING = "gauging", "Gauging demand"
    NO_SUPPLIER = "no_supplier", "No supplier yet"
    SEEDED = "seeded", "Seeded a campaign"
    CLOSED = "closed", "Closed"


class SupportStatus(models.TextChoices):
    OPEN = "open", "Open"
    PENDING = "pending", "Pending customer"
    RESOLVED = "resolved", "Resolved"


class AuthorType(models.TextChoices):
    CUSTOMER = "customer", "Customer"
    STAFF = "staff", "Staff"
