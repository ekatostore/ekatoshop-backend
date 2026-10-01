from django.db import models


class AccountType(models.TextChoices):
    ASSET = "asset", "Asset"
    LIABILITY = "liability", "Liability"
    EQUITY = "equity", "Equity"
    INCOME = "income", "Income"
    EXPENSE = "expense", "Expense"


class NormalBalance(models.TextChoices):
    DEBIT = "debit", "Debit"
    CREDIT = "credit", "Credit"


class JournalSource(models.TextChoices):
    PAYMENT = "payment", "Customer payment"
    RELEASE = "release", "Escrow release"
    REFUND = "refund", "Refund"
    SUPPLIER_PAYMENT = "supplier_payment", "Supplier payment"
    SETTLEMENT = "settlement", "Paystack settlement"
    WALLET = "wallet", "Wallet"
    ADJUSTMENT = "adjustment", "Adjustment"
    RECONCILIATION = "reconciliation", "Reconciliation"
    REVERSAL = "reversal", "Reversal"
