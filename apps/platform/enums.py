from django.db import models


class SettingGroup(models.TextChoices):
    CAMPAIGN = "campaign", "Campaign defaults"
    REFUND = "refund", "Refund policy"
    MONEY = "money", "Money & FX"
    TAX = "tax", "Tax & duty"
    NOTIFICATIONS = "notifications", "Notifications"
    COMPANY = "company", "Company profile"


class JobStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    DONE = "done", "Done"
    FAILED = "failed", "Failed"


class ImportType(models.TextChoices):
    CATALOG = "catalog", "Catalog"


class ExportType(models.TextChoices):
    ORDERS = "orders", "Orders"
    CUSTOMERS = "customers", "Customers"


class ReportFrequency(models.TextChoices):
    DAILY = "daily", "Daily"
    WEEKLY = "weekly", "Weekly"
    MONTHLY = "monthly", "Monthly"


class Weekday(models.TextChoices):
    MONDAY = "monday", "Monday"
    TUESDAY = "tuesday", "Tuesday"
    WEDNESDAY = "wednesday", "Wednesday"
    THURSDAY = "thursday", "Thursday"
    FRIDAY = "friday", "Friday"
    SATURDAY = "saturday", "Saturday"
    SUNDAY = "sunday", "Sunday"
