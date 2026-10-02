"""
Ledger read API (Finance/Owner only). There are intentionally NO write
endpoints: the ledger is mutated exclusively by services.post()/reverse()
from the money flows in later phases.
"""
import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import StaffTokenAuthentication
from apps.accounts.permissions import IsStaff, RoleAreaPermission

from . import services
from .models import JournalEntry, JournalLine, LedgerAccount
from .serializers import (
    AccountBalanceSerializer,
    JournalEntrySerializer,
    JournalLineSerializer,
    LedgerAccountSerializer,
)


class _FinanceReadViewSet(viewsets.ReadOnlyModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "ledger_finance"


class LedgerAccountViewSet(_FinanceReadViewSet):
    queryset = LedgerAccount.objects.all()
    serializer_class = LedgerAccountSerializer
    filterset_fields = ["type", "is_control", "is_active"]

    @extend_schema(
        tags=["Ledger"], summary="Trial balance (per-account totals)",
        parameters=[OpenApiParameter("as_of", OpenApiTypes.DATETIME,
                    description="Balances as of this instant (ISO 8601).")],
        responses={200: AccountBalanceSerializer(many=True)})
    @action(detail=False, methods=["get"])
    def balances(self, request):
        from django.utils.dateparse import parse_datetime
        raw = request.query_params.get("as_of")
        as_of = parse_datetime(raw) if raw else None
        rows = services.balance_rows(as_of=as_of)
        return Response(AccountBalanceSerializer(rows, many=True).data)


class JournalEntryFilter(django_filters.FilterSet):
    posted_from = django_filters.IsoDateTimeFilter(field_name="posted_at", lookup_expr="gte")
    posted_to = django_filters.IsoDateTimeFilter(field_name="posted_at", lookup_expr="lte")

    class Meta:
        model = JournalEntry
        fields = ["source_type", "source_id", "posted_from", "posted_to"]


class JournalLineFilter(django_filters.FilterSet):
    posted_from = django_filters.IsoDateTimeFilter(field_name="posted_at", lookup_expr="gte")
    posted_to = django_filters.IsoDateTimeFilter(field_name="posted_at", lookup_expr="lte")

    class Meta:
        model = JournalLine
        fields = ["account", "customer_id", "order_id", "po_id", "refund_id",
                  "supplier_id", "currency", "posted_from", "posted_to"]


class JournalEntryViewSet(_FinanceReadViewSet):
    queryset = JournalEntry.objects.select_related("actor").prefetch_related(
        "lines__account").all()
    serializer_class = JournalEntrySerializer
    filterset_class = JournalEntryFilter
    search_fields = ["description"]
    ordering_fields = ["entry_no", "posted_at"]


class JournalLineViewSet(_FinanceReadViewSet):
    queryset = JournalLine.objects.select_related("account", "journal_entry").all()
    serializer_class = JournalLineSerializer
    filterset_class = JournalLineFilter
    ordering_fields = ["posted_at"]
    # Newest first. Every line of a journal entry shares its posted_at, so
    # posted_at alone leaves their order open - and paginating an open order can
    # skip or repeat lines between pages.
    ordering = ["-posted_at", "-journal_entry__entry_no", "id"]
    TIE_BREAKERS = ("-journal_entry__entry_no", "id")

    def filter_queryset(self, queryset):
        """Whatever order was asked for (?ordering=posted_at ...), finish with the
        tie-breakers so every page is stable."""
        qs = super().filter_queryset(queryset)
        order = list(qs.query.order_by) or ["-posted_at"]
        taken = {f.lstrip("-") for f in order}
        return qs.order_by(*order, *[f for f in self.TIE_BREAKERS if f.lstrip("-") not in taken])



class CashMovementsView(APIView):
    """GET ?date=YYYY-MM-DD[&account=1000,1010,1020] - the transaction ledger."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Ledger"], summary="Cash movements for a day",
                   parameters=[OpenApiParameter("date", OpenApiTypes.DATE,
                                                OpenApiParameter.QUERY, required=True),
                               OpenApiParameter("account", OpenApiTypes.STR,
                                                OpenApiParameter.QUERY,
                                                description="Comma list of 1000/1010/1020")], responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from django.utils.dateparse import parse_date
        from rest_framework.exceptions import PermissionDenied, ValidationError

        from apps.accounts.permissions import has_area_permission

        from .cash import cash_movements
        if not has_area_permission(request.user, "ledger_finance", "view"):
            raise PermissionDenied("You lack 'view' on ledger & finance.")
        day = parse_date(request.query_params.get("date") or "")
        if day is None:
            raise ValidationError({"date": "Use YYYY-MM-DD."})
        accounts = [a.strip() for a in (request.query_params.get("account") or "").split(",")
                    if a.strip()] or None
        return Response(cash_movements(day, accounts))
