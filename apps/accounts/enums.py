"""Enumerations for identity & access."""
from django.db import models


class SystemRole(models.TextChoices):
    OWNER = "Owner", "Owner"
    FINANCE = "Finance", "Finance"
    OPS_MANAGER = "Ops manager", "Ops manager"
    SUPPORT = "Support", "Support"
    WAREHOUSE = "Warehouse", "Warehouse"


class PermissionArea(models.TextChoices):
    CAMPAIGNS = "campaigns", "Campaigns"
    SHIPMENTS = "shipments", "Shipments & stages"
    PURCHASE_ORDERS = "purchase_orders", "Purchase orders"
    ORDERS_CUSTOMERS = "orders_customers", "Orders & customers"
    REFUNDS_PAYOUTS = "refunds_payouts", "Refunds & payouts"
    LEDGER_FINANCE = "ledger_finance", "Ledger & finance"
    MESSAGING = "messaging", "Messaging templates"
    SETTINGS_ADMIN = "settings_admin", "Settings & admin users"


class PermissionAction(models.TextChoices):
    VIEW = "view", "View"
    CREATE = "create", "Create"
    EDIT = "edit", "Edit"
    APPROVE = "approve", "Approve"


class ContactChannel(models.TextChoices):
    SMS = "sms", "SMS"
    PUSH = "push", "Push"
    WHATSAPP = "whatsapp", "WhatsApp"
    EMAIL = "email", "Email"


class Language(models.TextChoices):
    EN = "en", "English"
    TW = "tw", "Twi"


class VerificationPurpose(models.TextChoices):
    SIGNUP = "signup", "Sign up"
    LOGIN = "login", "Login"
    RESET = "reset", "Password reset"


class InvitationStatus(models.TextChoices):
    INVITED = "invited", "Invited"
    ACCEPTED = "accepted", "Accepted"
    EXPIRED = "expired", "Expired"
