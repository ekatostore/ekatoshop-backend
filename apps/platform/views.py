"""
Platform API: settings (settings_admin), audit log (settings_admin, read-only),
and analytics dashboards gated by the most relevant area.
"""
import django_filters
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_field,
    extend_schema_view,
)
from rest_framework import serializers as drf  # noqa: F401
from rest_framework import viewsets
from rest_framework.filters import OrderingFilter
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.negotiation import FileDownloadNegotiation
from apps.accounts.auth import StaffTokenAuthentication
from apps.accounts.permissions import IsStaff, RoleAreaPermission, has_area_permission
from apps.common import cloudinary
from apps.common.errors import api_error
from apps.common.responses import (
    CampaignFunnelResponse,
    ErrorResponse,
    FinancialSummaryResponse,
    OperationsSummaryResponse,
    SettingGroupResponse,
    SettingGroupSchema,
    SettingsResponse,
    UploadSignatureResponse,
)

from . import services
from .defaults import DEFAULTS, GROUP_LABELS, SETTINGS_SCHEMA
from .enums import SettingGroup
from .models import AuditLog, Setting
from .serializers import (
    AuditLogSerializer,
    SettingsUpdateSerializer,
    UploadSignRequestSerializer,
)


@extend_schema_field(OpenApiTypes.BINARY)
class _BinaryFileField(drf.FileField):
    pass


class CatalogImportRequestSerializer(drf.Serializer):
    file = _BinaryFileField(help_text="CSV file: sku_code,title,category,landed_cost,warranty")

@extend_schema_view(
    get=extend_schema(
        tags=["Platform · Settings"], summary="Get all settings groups",
        request=None,
        responses={200: SettingsResponse}),
)
class SettingsView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "settings_admin"

    def get(self, request):
        """Every group's effective values, plus `_meta` = {group: {updated_by,
        updated_at}} for the "last edited by" line."""
        out = {g: services.get_settings(g) for g in DEFAULTS}
        rows = {s.group: s for s in Setting.objects.select_related("last_edited_by")}
        out["_meta"] = {g: {"updated_by": (rows[g].last_edited_by.full_name
                                           if g in rows and rows[g].last_edited_by_id else None),
                            "updated_at": rows[g].updated_at if g in rows else None}
                        for g in DEFAULTS}
        return Response(out)


@extend_schema_view(
    put=extend_schema(
        tags=["Platform · Settings"], summary="Update a settings group (partial merge)",
        request=SettingsUpdateSerializer,
        responses={200: SettingGroupResponse}),
)
class SettingsGroupView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "settings_admin"

    def put(self, request, group):
        if group not in SettingGroup.values:
            raise ValidationError({"group": "Unknown settings group."})
        from .defaults import upgrade_payload
        from .settings_validation import validate_payload
        ser = SettingsUpdateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        current = upgrade_payload(
            group, getattr(Setting.objects.filter(group=group).first(), "payload", {}) or {})
        current.update(validate_payload(group, ser.validated_data["payload"]))  # partial merge
        services.set_settings(group, current, actor=request.user)
        # The storefront's cached config reads several groups (company, refund, notifications):
        # drop it so a saved change shows on the next page load, not 10 minutes later.
        from django.core.cache import cache
        cache.delete("shop_config_v1")
        return Response({"group": group, "payload": services.get_settings(group)})




class _AnalyticsView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]
    area = None

    def _guard(self, request):
        if not has_area_permission(request.user, self.area, "view"):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied(f"You lack 'view' on {self.area}.")


@extend_schema_view(
    get=extend_schema(
        tags=["Platform · Analytics"], summary="Financial dashboard",
        request=None,
        responses={200: FinancialSummaryResponse}),
)
class FinancialSummaryView(_AnalyticsView):
    area = "ledger_finance"

    def get(self, request):
        self._guard(request)
        qp = request.query_params
        if qp.get("month"):
            return Response(services.financial_dashboard(qp["month"]))
        if qp.get("as_of"):
            from datetime import datetime, time

            from django.utils import timezone
            from django.utils.dateparse import parse_date
            day = parse_date(qp["as_of"])
            if day is None:
                raise ValidationError({"as_of": "Use YYYY-MM-DD."})
            as_of = min(datetime.combine(day, time.max, tzinfo=timezone.get_current_timezone()),
                        timezone.now())
            return Response(services.cover_ratio(as_of))
        data = services.financial_summary()
        return Response({k: (str(v) if hasattr(v, "quantize") else v)
                         for k, v in data.items()})


@extend_schema_view(
    get=extend_schema(
        tags=["Platform · Analytics"], summary="Campaign funnel & success rate",
        request=None,
        responses={200: CampaignFunnelResponse}),
)
class CampaignFunnelView(_AnalyticsView):
    area = "campaigns"

    def get(self, request):
        self._guard(request)
        return Response(services.campaign_funnel())


@extend_schema_view(
    get=extend_schema(
        tags=["Platform · Analytics"], summary="Operations summary",
        request=None,
        responses={200: OperationsSummaryResponse}),
)
class OperationsSummaryView(_AnalyticsView):
    area = "orders_customers"

    def get(self, request):
        self._guard(request)
        return Response(services.operations_summary())


from django.http import HttpResponse  # noqa: E402
from rest_framework.parsers import FormParser, MultiPartParser  # noqa: E402
from rest_framework.permissions import IsAuthenticated  # noqa: E402

from .models import ExportJob  # noqa: E402
from .serializers import ExportJobSerializer, ImportJobSerializer  # noqa: E402


@extend_schema_view(
    post=extend_schema(
        tags=["Platform · Data"], summary="Bulk catalog CSV import",
        request={"multipart/form-data": CatalogImportRequestSerializer},
        responses={201: ImportJobSerializer}),
)
class CatalogImportView(APIView):
    """Bulk product upsert from a CSV upload (dedupe by sku_code). Campaigns area."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "campaigns"
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        f = request.FILES.get("file")
        if not f:
            raise ValidationError({"file": "Upload a CSV file under the 'file' field."})
        text = f.read().decode("utf-8-sig")
        dry = request.query_params.get("dry_run") in ("1", "true")
        job = services.run_catalog_import(text, f.name, actor=request.user, dry_run=dry)
        if dry:
            return Response(job)          # plain dict, nothing written
        return Response(ImportJobSerializer(job).data, status=201)


# `format` is these endpoints' own parameter (csv|xlsx|pdf); see apps/common/negotiation.py.
_IgnoreFormatNegotiation = FileDownloadNegotiation


@extend_schema_view(
    get=extend_schema(
        tags=["Platform · Data"], summary="Export orders CSV (PII, logged)",
        parameters=[OpenApiParameter("status", OpenApiTypes.STR, OpenApiParameter.QUERY,
                                     required=False, description="Comma-separated."),
                    OpenApiParameter("campaign", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                     required=False),
                    OpenApiParameter("created_after", OpenApiTypes.DATE,
                                     OpenApiParameter.QUERY, required=False)],
        request=None,
        responses={200: OpenApiResponse(OpenApiTypes.BINARY, description="orders.csv")}),
)
class ExportOrdersView(APIView):
    """Orders CSV export (contains customer phone -> logged as a PII export)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "orders_customers"

    content_negotiation_class = _IgnoreFormatNegotiation

    def get(self, request):
        """Filters: every `orders/` list filter (status, status__in, campaign,
        created_after, created_before, region, refund_open, payment_status,
        chosen_tier, customer, search, channel, device). format=csv|xlsx|pdf.
        columns=order,status,payment,customer_pii (default: all but customer_pii).
        customer_pii needs orders_customers edit. Every export is audit-logged."""
        from apps.accounts.permissions import has_area_permission
        qp = request.query_params
        fmt = qp.get("format", "csv")
        if fmt not in ("csv", "xlsx", "pdf"):
            raise ValidationError({"format": ["Use csv, xlsx or pdf."]})
        cols = [c.strip() for c in (qp.get("columns") or "order,status,payment").split(",")
                if c.strip()]
        bad = set(cols) - set(services.EXPORT_COLUMN_GROUPS)
        if bad:
            raise ValidationError({"columns": [f"Unknown: {', '.join(sorted(bad))}."]})
        if "customer_pii" in cols and not has_area_permission(request.user, "orders_customers",
                                                                "edit"):
            raise PermissionDenied("Exporting customer details needs orders_customers edit.")
        body, content_type, filename = services.export_orders(
            actor=request.user, params=qp, fmt=fmt, columns=cols, request=request)
        resp = HttpResponse(body, content_type=content_type)
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp


@extend_schema_view(
    get=extend_schema(
        tags=["Platform · Data"], summary="Export customers CSV (PII, logged)",
        request=None,
        responses={200: OpenApiResponse(OpenApiTypes.BINARY, description="customers.csv")}),
)
class ExportCustomersView(APIView):
    """Customers CSV export - PII. Requires orders_customers EDIT (stronger bar)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, IsAuthenticated]

    def get(self, request):
        if not has_area_permission(request.user, "orders_customers", "edit"):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("Exporting customer PII requires edit on orders & customers.")
        text, _n = services.export_customers_csv(actor=request.user)
        resp = HttpResponse(text, content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="customers.csv"'
        return resp


@extend_schema_view(get=extend_schema(
    tags=["Platform · Data"], summary="Export campaigns CSV",
    parameters=[OpenApiParameter("status", OpenApiTypes.STR, OpenApiParameter.QUERY,
                                 required=False),
                OpenApiParameter("category", OpenApiTypes.UUID, OpenApiParameter.QUERY,
                                 required=False)],
    responses={200: OpenApiResponse(OpenApiTypes.BINARY, description="campaigns.csv")}))
class ExportCampaignsView(APIView):
    """Campaigns CSV export (no PII). Requires campaigns view."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "campaigns"

    def get(self, request):
        text, _n = services.export_campaigns_csv(
            actor=request.user, status=request.query_params.get("status"),
            category=request.query_params.get("category"))
        resp = HttpResponse(text, content_type="text/csv")
        resp["Content-Disposition"] = 'attachment; filename="campaigns.csv"'
        return resp


class ExportJobViewSet(viewsets.ReadOnlyModelViewSet):
    """Export audit history (compliance). Owner-level."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "settings_admin"
    serializer_class = ExportJobSerializer
    queryset = ExportJob.objects.select_related("created_by").order_by("-created_at")
    filterset_fields = ["type", "includes_pii"]


class CloudinaryUploadSignView(APIView):
    """Sign a Cloudinary direct upload (staff). The client POSTs the file plus
    these params to `upload_url`, then stores the returned `secure_url` on the
    image record. Bytes never pass through this server."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(
        tags=["Platform · Uploads"],
        summary="Sign a Cloudinary direct upload",
        request=UploadSignRequestSerializer,
        responses={200: UploadSignatureResponse, 503: ErrorResponse})
    def post(self, request):
        ser = UploadSignRequestSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from django.conf import settings
        base = settings.CLOUDINARY_UPLOAD_FOLDER
        sub = ser.validated_data["folder"]
        folder = f"{base}/{sub}" if base else sub
        extra = None
        if sub == "avatars":                       # your own folder only
            from apps.accounts.avatars import ALLOWED_FORMATS, folder_for
            folder = folder_for("staff", request.user.id)
            extra = {"allowed_formats": ALLOWED_FORMATS}
        try:
            payload = cloudinary.build_upload_signature(folder, extra=extra)
        except cloudinary.CloudinaryNotConfigured:
            return api_error("storage_unconfigured",
                             "Image storage is not configured.", 503)
        return Response(payload)


class SettingsSchemaView(APIView):
    """Typed metadata for each setting so the admin can render per-key form
    controls (toggles, number inputs, selects) with current values, instead of
    editing raw JSON. Save via PUT /settings/<group>/ as before."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "settings_admin"

    @extend_schema(tags=["Platform · Settings"],
                   summary="Setting field metadata (for typed editors)",
                   responses={200: SettingGroupSchema(many=True)})
    def get(self, request):
        out = []
        for group, keys in SETTINGS_SCHEMA.items():
            values = services.get_settings(group)
            fields = []
            for key, meta in keys.items():
                fields.append({
                    "key": key, "default": DEFAULTS[group][key],
                    "value": values.get(key, DEFAULTS[group][key]), **meta})
            out.append({"group": group,
                        "label": GROUP_LABELS.get(group, group.title()),
                        "fields": fields})
        return Response(out)


class AuditLogFilter(django_filters.FilterSet):
    actor = django_filters.CharFilter(method="filter_actor",
                                      help_text="A staff UUID, or `system` for jobs/webhooks.")
    occurred_after = django_filters.IsoDateTimeFilter(method="filter_after")
    occurred_before = django_filters.IsoDateTimeFilter(method="filter_before")

    class Meta:
        model = AuditLog
        fields = ["action", "target_type", "actor", "occurred_after", "occurred_before"]

    def filter_actor(self, qs, name, value):
        if value == "system":
            return qs.filter(actor__isnull=True)
        import uuid as _uuid
        try:
            return qs.filter(actor_id=_uuid.UUID(value))
        except ValueError as exc:
            raise ValidationError({"actor": ["A staff id or 'system'."]}) from exc

    def filter_after(self, qs, name, value):
        return qs.filter(occurred_at__gte=value)

    def filter_before(self, qs, name, value):
        return qs.filter(occurred_at__lte=value)


def _date_or_datetime(v, end=False):
    """'2026-09-14' or an ISO datetime -> aware datetime (a bare date covers the day)."""
    from datetime import datetime, time

    from django.utils import timezone
    from django.utils.dateparse import parse_date, parse_datetime
    dt = parse_datetime(v)
    if dt is None:
        d = parse_date(v)
        if d is None:
            return v
        dt = datetime.combine(d, time.max if end else time.min)
    return timezone.make_aware(dt) if timezone.is_naive(dt) else dt


def audit_queryset(user, params):
    """The rows this user may read, filtered like the list. settings_admin sees
    everything; ledger_finance view (without settings_admin) sees money rows only."""
    from apps.accounts.permissions import has_area_permission

    from .audit import MONEY_TARGETS
    qs = AuditLog.objects.select_related("actor").all()
    if not has_area_permission(user, "settings_admin", "view"):
        qs = qs.filter(target_type__in=MONEY_TARGETS)
    params = params.copy()
    for k, end in (("occurred_after", False), ("occurred_before", True)):
        if params.get(k):
            params[k] = _date_or_datetime(params[k], end=end)
    f = AuditLogFilter(params, queryset=qs)
    if not f.is_valid():
        raise ValidationError(f.errors)
    qs = f.qs
    q = (params.get("search") or "").strip()
    if q:
        from django.db.models import Q
        qs = qs.filter(Q(target_ref__icontains=q) | Q(action__icontains=q)
                       | Q(actor_name__icontains=q))
    return qs


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    """settings_admin view: everything. ledger_finance view: money rows only
    (refunds, POs, reconciliation, transfers, refund batches, ledger)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]
    serializer_class = AuditLogSerializer
    queryset = AuditLog.objects.none()      # router basename only; see get_queryset
    filter_backends = [OrderingFilter]
    ordering_fields = ["occurred_at"]
    ordering = ["-occurred_at"]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        from apps.accounts.permissions import has_area_permission
        if not (has_area_permission(request.user, "settings_admin", "view")
                or has_area_permission(request.user, "ledger_finance", "view")):
            raise PermissionDenied("You lack 'view' on settings & admin or ledger & finance.")

    def get_queryset(self):
        return audit_queryset(self.request.user, self.request.query_params)


class AuditExportView(APIView):
    """GET platform/export/audit/?format=csv|xlsx + the list's filters. The export
    is itself audited and recorded as an export job."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]
    content_negotiation_class = _IgnoreFormatNegotiation

    @extend_schema(tags=["Platform · Data"], summary="Export the audit log", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from apps.accounts.permissions import has_area_permission
        if not (has_area_permission(request.user, "settings_admin", "view")
                or has_area_permission(request.user, "ledger_finance", "view")):
            raise PermissionDenied("You lack 'view' on settings & admin or ledger & finance.")
        fmt = request.query_params.get("format", "csv")
        if fmt not in ("csv", "xlsx"):
            raise ValidationError({"format": ["Use csv or xlsx."]})
        body, ctype, filename = services.export_audit(
            actor=request.user, qs=audit_queryset(request.user, request.query_params),
            params=request.query_params, fmt=fmt)
        resp = HttpResponse(body, content_type=ctype)
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp


class CompanyProfileSerializer(drf.Serializer):     # DRF's serializers are imported as `drf` here
    name = drf.CharField()
    address = drf.CharField(allow_blank=True)
    tin = drf.CharField(allow_blank=True)
    email = drf.CharField(allow_blank=True)
    phone = drf.CharField(allow_blank=True)


@extend_schema(tags=["Platform · Settings"], summary="Company profile (name, address, TIN, contact) for documents",
               responses=CompanyProfileSerializer)
class CompanyProfileView(APIView):
    """GET platform/company/ - what purchase orders and receipts print as the
    company. Any staff member can read it (unlike the full settings, which need
    settings & admin): only these document fields, nothing else from settings.
    Edited in Settings -> All settings -> Company profile."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def get(self, request):
        c = services.get_settings("company")
        tax = services.get_settings("tax")
        return Response({
            "name": c.get("name") or "Ekatostore",
            "address": c.get("address") or "",
            "tin": c.get("tin") or tax.get("tin") or "",
            "email": c.get("email") or "",
            "phone": c.get("phone") or "",
        })

