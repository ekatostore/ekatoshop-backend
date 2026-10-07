"""Ops console endpoints: global search and report schedules."""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import mixins, viewsets
from rest_framework.response import Response
from apps.common.throttles import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.auth import StaffTokenAuthentication
from apps.accounts.permissions import IsStaff
from apps.platform.models import ReportSchedule

from . import schedules
from .search import GROUPS, search
from .serializers import (
    ReportScheduleSerializer,
    SearchResponse,
    StaffOrderSerializer,
)


@extend_schema_view(get=extend_schema(
    tags=["Ops"], summary="Global search (⌘K)",
    description="Searches every area the caller can view. Phone numbers match in any "
                "format and include that customer's orders and payments; payment "
                "references (MoMo receipt, Paystack) match transactions. Empty groups "
                "are omitted. Queries shorter than 2 characters return no groups.",
    parameters=[
        OpenApiParameter("q", OpenApiTypes.STR, OpenApiParameter.QUERY, required=True),
        OpenApiParameter("groups", OpenApiTypes.STR, OpenApiParameter.QUERY,
                         description="Comma-separated subset of: " + ", ".join(GROUPS)),
        OpenApiParameter("limit", OpenApiTypes.INT, OpenApiParameter.QUERY,
                         description="Hits per group, 1–20 (default 5)."),
    ],
    responses={200: SearchResponse}))
class GlobalSearchView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "search"

    def get(self, request):
        qp = request.query_params
        groups = [g.strip() for g in (qp.get("groups") or "").split(",") if g.strip()]
        try:
            limit = max(1, min(20, int(qp.get("limit", 5))))
        except ValueError:
            limit = 5
        from apps.common.pii import for_viewer
        return Response(for_viewer(request.user, search(request.user, qp.get("q", ""), groups=groups or None,
                                                        limit=limit)))


@extend_schema_view(
    list=extend_schema(tags=["Ops"], summary="My report schedules"),
    retrieve=extend_schema(tags=["Ops"], summary="One report schedule"),
    create=extend_schema(tags=["Ops"], summary="Schedule a report"),
    destroy=extend_schema(tags=["Ops"], summary="Delete a report schedule"),
)
class ReportScheduleViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                            mixins.CreateModelMixin, mixins.DestroyModelMixin,
                            viewsets.GenericViewSet):
    """Each staff member sees and manages their own schedules. `?report=<slug>`
    filters the list. Unpaginated."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]
    serializer_class = ReportScheduleSerializer
    pagination_class = None

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        _require_reports(request.user)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):   # API docs: no signed-in staff member to filter by
            return ReportSchedule.objects.none()
        qs = ReportSchedule.objects.filter(created_by=self.request.user)
        report = self.request.query_params.get("report")
        return qs.filter(report=report) if report else qs

    def perform_create(self, serializer):
        obj = serializer.save(created_by=self.request.user)
        obj.next_run_at = schedules.next_run(obj)
        obj.save(update_fields=["next_run_at", "updated_at"])



class StaffPlaceOrderView(APIView):
    """POST ops/customers/{id}/orders/ - orders_customers create; recording MoMo or
    cash also needs the money permission (Owner/Finance). Idempotency-Key supported."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Ops"], summary="Place an order for a customer",
                   request=StaffOrderSerializer, responses=OpenApiTypes.OBJECT)
    def post(self, request, customer_id):
        from django.shortcuts import get_object_or_404
        from rest_framework.exceptions import PermissionDenied

        from apps.accounts.models import Customer
        from apps.accounts.permissions import ensure_can_move_money, has_area_permission
        from apps.campaigns.models import Campaign
        from apps.common.models import IdempotencyRecord
        from apps.engagement.models import CustomerAddress
        from apps.orders import services as osvc
        if not has_area_permission(request.user, "orders_customers", "create"):
            raise PermissionDenied("You lack 'create' on orders & customers.")
        customer = get_object_or_404(Customer, id=customer_id)
        ser = StaffOrderSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        if d["payment"]["method"] in ("momo", "cash"):
            ensure_can_move_money(request.user)
        key = (request.headers.get("Idempotency-Key") or "")[:80]
        scope = f"staff-order:{customer.id}"
        if key:
            rec = IdempotencyRecord.objects.filter(scope=scope, key=key).first()
            if rec:
                return Response(rec.response, status=rec.status_code)
        campaign = get_object_or_404(Campaign, id=d["campaign"])
        address = (get_object_or_404(CustomerAddress, id=d["address"], customer=customer)
                   if d.get("address") else None)
        order, link = osvc.staff_place_order(customer=customer, campaign=campaign,
                                             quantity=d["quantity"], tier_id=d.get("tier"),
                                             address=address, payment=d["payment"],
                                             actor=request.user)
        body = {"id": str(order.id), "code": order.code, "status": order.status,
                "escrow_state": order.escrow_state, "total_amount": str(order.total_amount),
                "payment_link": link}
        if key:
            IdempotencyRecord.objects.create(scope=scope, key=key, status_code=201,
                                             response=body)
        return Response(body, status=201)



def _require_reports(user):
    from rest_framework.exceptions import PermissionDenied

    from apps.accounts.permissions import has_area_permission
    if not has_area_permission(user, "ledger_finance", "view"):
        raise PermissionDenied("You lack 'view' on ledger & finance.")


_REPORT_PARAMS = [OpenApiParameter(n, OpenApiTypes.STR, OpenApiParameter.QUERY)
                  for n in ("window", "channel", "device", "buyer", "compare")]


class ReportsOverviewView(APIView):
    """GET ops/reports/ - overview tiles + kpis/funnel/top_categories."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Ops · Reports"], summary="Analytics overview",
                   parameters=_REPORT_PARAMS, responses=OpenApiTypes.OBJECT, operation_id='ops_reports_overview')
    def get(self, request):
        from . import reports
        _require_reports(request.user)
        return Response(reports.overview(reports.validate_query(request.query_params)))


class ReportDetailView(APIView):
    """GET ops/reports/{slug}/ - FunnelReport."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Ops · Reports"], summary="Report drill-down",
                   parameters=_REPORT_PARAMS, responses=OpenApiTypes.OBJECT, operation_id='ops_reports_detail')
    def get(self, request, slug):
        from . import reports
        _require_reports(request.user)
        return Response(reports.report(slug, reports.validate_query(request.query_params)))


class ReportExportView(APIView):
    """GET ops/reports/{slug}/export/ - the drill-down as CSV."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Ops · Reports"], summary="Report drill-down as CSV",
                   parameters=_REPORT_PARAMS,
                   responses={(200, "text/csv"): OpenApiTypes.STR})
    def get(self, request, slug):
        from django.http import HttpResponse

        from . import reports
        _require_reports(request.user)
        text, filename = reports.report_csv(slug, reports.validate_query(request.query_params))
        resp = HttpResponse(text, content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = f'attachment; filename="{filename}"'
        return resp
