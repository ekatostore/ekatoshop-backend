"""
Double-entry ledger (Phase 4) - the financial source of truth.

Design principles applied:
  * Append-only: journal_entry / journal_line rows are never updated or deleted.
    Enforced at the DB level by triggers (migration 0003) and, in production,
    by revoking UPDATE/DELETE on the app role. Corrections are reversing entries.
  * Balanced by construction: the posting service guarantees Sum(debits) ==
    Sum(credits); a CHECK constraint guarantees each line has exactly one side.
  * Gapless numbering: entry_no comes from a locked counter row.
  * No HTTP mutation: there are no write endpoints; only services.post() writes.

Partitioning note: the architecture calls for monthly RANGE partitioning of the
journal tables. That is deferred to a dedicated Postgres migration (pg_partman
or range conversion) at deploy time - doing it now would force a project-wide
partition backend that breaks the test story for zero benefit at current volume.
The design stays partition-ready: posted_at is present and indexed, and rows are
immutable, so conversion is mechanical.
"""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from .enums import AccountType, JournalSource, NormalBalance


class LedgerAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=80)
    type = models.CharField(max_length=10, choices=AccountType.choices)
    normal_balance = models.CharField(max_length=6, choices=NormalBalance.choices)
    currency = models.CharField(max_length=3, default="GHS")
    is_control = models.BooleanField(
        default=False, help_text="Uses subledger dimensions on lines.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("code",)

    def __str__(self):
        return f"{self.code} {self.name}"


class LedgerCounter(models.Model):
    """Locked counter row backing gapless journal-entry numbering."""

    name = models.CharField(max_length=40, primary_key=True)
    value = models.BigIntegerField(default=0)

    def __str__(self):
        return f"{self.name}={self.value}"


class JournalEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    posted_at = models.DateTimeField(default=timezone.now, db_index=True)
    entry_no = models.BigIntegerField(unique=True)
    source_type = models.CharField(max_length=20, choices=JournalSource.choices)
    source_id = models.UUIDField(null=True, blank=True)
    reversal_of = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="reversals")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="journal_entries", help_text="Null = System.")
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ("-entry_no",)
        verbose_name_plural = "journal entries"

    def __str__(self):
        return f"JE#{self.entry_no} {self.source_type}"


class JournalLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    posted_at = models.DateTimeField(db_index=True)  # copied from entry (partition key)
    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.PROTECT, related_name="lines")
    account = models.ForeignKey(LedgerAccount, on_delete=models.PROTECT, related_name="lines")
    debit_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    credit_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default="GHS")

    # Subledger dimensions (polymorphic; plain UUIDs - the referenced tables live
    # in other apps and some don't exist until later phases).
    customer_id = models.UUIDField(null=True, blank=True, db_index=True)
    order_id = models.UUIDField(null=True, blank=True, db_index=True)
    po_id = models.UUIDField(null=True, blank=True)
    refund_id = models.UUIDField(null=True, blank=True)
    supplier_id = models.UUIDField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(debit_amount__gt=0, credit_amount=0)
                    | models.Q(credit_amount__gt=0, debit_amount=0)
                ),
                name="journalline_exactly_one_side",
            ),
        ]

    def __str__(self):
        side = f"Dr {self.debit_amount}" if self.debit_amount else f"Cr {self.credit_amount}"
        return f"{self.account.code} {side}"
