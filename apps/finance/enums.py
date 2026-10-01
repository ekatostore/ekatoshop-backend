from django.db import models


class TransferPurpose(models.TextChoices):
    REFUND = "refund", "Refund"
    OWNER_SWEEP = "owner_sweep", "Owner sweep"


class TransferDestination(models.TextChoices):
    BANK = "bank", "Bank"
    MOMO = "momo", "Mobile money"
    ORIGINAL = "original", "Back to the paying card / wallet"


class TransferStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    SUCCESS = "success", "Success"
    FAILED = "failed", "Failed"
    REVERSED = "reversed", "Reversed"


class RefundStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    PROCESSING = "processing", "Processing"
    COMPLETED = "completed", "Completed"
    FAILED = "failed", "Failed"


class RefundResolution(models.TextChoices):
    RETRY = "retry", "Retry"
    MANUAL_NUMBER = "manual_number", "Manual number"
    STORE_CREDIT = "store_credit", "Store credit"


class ReconResult(models.TextChoices):
    MATCHED = "matched", "Matched"
    PROVIDER_ONLY = "provider_only", "In provider, not in ledger"
    MISSING_AT_PROVIDER = "missing_at_provider", "In ledger, not in provider"
    AMOUNT_MISMATCH = "amount_mismatch", "Amount mismatch"
