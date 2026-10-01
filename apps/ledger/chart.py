"""
Canonical chart of accounts. Single source of truth for app code.
The seed migration hard-codes the same rows (migrations must not import app
code); a test asserts the DB matches this to catch drift.
"""
from .enums import AccountType as T
from .enums import NormalBalance as NB

# Account code constants (use these everywhere, never magic strings).
CASH_PAYSTACK = "1000"
CASH_HOLDING = "1010"
CASH_OPERATING = "1020"
SUPPLIER_PREPAYMENT = "1200"
CUSTOMER_ESCROW = "2000"
CUSTOMER_WALLET = "2100"
REFUNDS_PAYABLE = "2200"
VAT_PAYABLE = "2300"
ACCRUED_FREIGHT_DUTY = "2400"
SALES_REVENUE = "4000"
DELIVERY_INCOME = "4100"
COGS = "5000"
FREIGHT_EXPENSE = "5010"
DUTY_EXPENSE = "5020"
REFERRAL_EXPENSE = "5100"
PROCESSING_FEES = "5200"

# (code, name, type, normal_balance, is_control)
CHART = [
    (CASH_PAYSTACK, "Cash - Paystack balance", T.ASSET, NB.DEBIT, False),
    (CASH_HOLDING, "Cash - Holding (Stanbic)", T.ASSET, NB.DEBIT, False),
    (CASH_OPERATING, "Cash - Operating", T.ASSET, NB.DEBIT, False),
    (SUPPLIER_PREPAYMENT, "Supplier prepayments", T.ASSET, NB.DEBIT, True),
    (CUSTOMER_ESCROW, "Customer escrow", T.LIABILITY, NB.CREDIT, True),
    (CUSTOMER_WALLET, "Customer wallet", T.LIABILITY, NB.CREDIT, True),
    (REFUNDS_PAYABLE, "Refunds payable", T.LIABILITY, NB.CREDIT, True),
    (VAT_PAYABLE, "VAT & levies payable", T.LIABILITY, NB.CREDIT, False),
    (ACCRUED_FREIGHT_DUTY, "Accrued freight & duty", T.LIABILITY, NB.CREDIT, True),
    (SALES_REVENUE, "Sales revenue", T.INCOME, NB.CREDIT, False),
    (DELIVERY_INCOME, "Delivery income", T.INCOME, NB.CREDIT, False),
    (COGS, "Cost of goods sold", T.EXPENSE, NB.DEBIT, False),
    (FREIGHT_EXPENSE, "Freight & logistics", T.EXPENSE, NB.DEBIT, False),
    (DUTY_EXPENSE, "Import duty & clearing", T.EXPENSE, NB.DEBIT, False),
    (REFERRAL_EXPENSE, "Referral / promo expense", T.EXPENSE, NB.DEBIT, False),
    (PROCESSING_FEES, "Payment processing fees", T.EXPENSE, NB.DEBIT, False),
]
