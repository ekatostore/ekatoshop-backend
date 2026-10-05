from rest_framework import serializers

from apps.common.drf_fields import LenientDecimalField
from .models import JournalEntry, JournalLine, LedgerAccount


class LedgerAccountSerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerAccount
        fields = ["id", "code", "name", "type", "normal_balance",
                  "currency", "is_control", "is_active"]


class JournalLineSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source="account.code", read_only=True)
    account_name = serializers.CharField(source="account.name", read_only=True)

    class Meta:
        model = JournalLine
        fields = ["id", "account", "account_code", "account_name",
                  "debit_amount", "credit_amount",
                  "currency", "customer_id", "order_id", "po_id", "refund_id",
                  "supplier_id", "posted_at"]


class JournalEntrySerializer(serializers.ModelSerializer):
    lines = JournalLineSerializer(many=True, read_only=True)

    class Meta:
        model = JournalEntry
        fields = ["id", "entry_no", "posted_at", "source_type", "source_id",
                  "reversal_of", "actor", "description", "lines"]


class AccountBalanceSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    type = serializers.CharField()
    currency = serializers.CharField()
    debit_total = LenientDecimalField(max_digits=16, decimal_places=2)
    credit_total = LenientDecimalField(max_digits=16, decimal_places=2)
    balance = LenientDecimalField(max_digits=16, decimal_places=2)
