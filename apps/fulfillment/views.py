"""
Fulfillment API.

Separation of duties:
  * Money actions (issue PO + release escrow, record supplier payment) require
    the hard money guard -> Owner/Finance only.
  * PO reads use the `shipments` area (view).
  * PO stage advance requires `shipments` EDIT, so Warehouse (edit, not create)
    can advance stages while Support/Finance (view only) cannot.
"""
import django_filters
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    extend_schema,
    extend_schema_view,
)
from rest_framework import serializers as drf  # noqa: F401
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import StaffTokenAuthentication
from apps.accounts.permissions import (
    IsStaff,
    MoneyMovementPermission,
    RoleAreaPermission,
    has_area_permission,
)
from apps.common.responses import (
    ReceiveLineResponse,
    SupplierPaymentResponse,
)

from . import enums, services
from .models import Courier, PurchaseOrder
from .serializers import (
    AdvancePOStageSerializer,
    CourierSerializer,
    ImportTrackingSerializer,
    IssuePOSerializer,
    ManualPOSerializer,
    LastMileResponseSerializer,
    POPreviewResponse,
    PurchaseOrderSerializer,
    SendPOSerializer,
    ShipmentCostInputSerializer,
    StageEstimatesSerializer,
    SupplierPaymentInputSerializer,
)


class PurchaseOrderFilter(django_filters.FilterSet):
    overdue = django_filters.BooleanFilter(
        method="filter_overdue", help_text="ETA passed and not yet shipped/received.")

    class Meta:
        model = PurchaseOrder
        fields = ["stage", "supplier", "campaign", "overdue"]

    def filter_overdue(self, qs, name, value):
        if value is None:
            return qs
        from django.db.models import Q
        from django.utils import timezone
        late = Q(eta__lt=timezone.now().date()) & ~Q(stage__in=["shipped", "received"])
        return qs.filter(late) if value else qs.exclude(late)


class PurchaseOrderViewSet(viewsets.ReadOnlyModelViewSet):
    """List/retrieve (shipments view); POST creates a manual PO (shipments create).
    Nothing is posted to the ledger until pay/."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "purchase_orders"
    serializer_class = PurchaseOrderSerializer
    queryset = (PurchaseOrder.objects.select_related("supplier", "campaign", "fx_rate")
                .prefetch_related("lines__product", "payments", "shipment_lines__shipment")
                .order_by("-issued_at"))
    filterset_class = PurchaseOrderFilter
    search_fields = ["code", "supplier__company_name", "campaign__code", "campaign__title"]

    @extend_schema(tags=["Fulfillment · Purchase Orders"], summary="Create a manual PO",
                   request=ManualPOSerializer, responses={201: PurchaseOrderSerializer})
    def create(self, request):
        from apps.campaigns.models import Campaign, FxRate
        from apps.catalog.models import Product, Supplier
        ser = ManualPOSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        lines = []
        for ln in d["lines"]:
            lines.append({**ln, "product": get_object_or_404(Product, id=ln["product"])
                          if ln.get("product") else None})
        po = services.create_manual_po(
            supplier=get_object_or_404(Supplier, id=d["supplier"]),
            campaign=get_object_or_404(Campaign, id=d["campaign"]) if d.get("campaign") else None,
            fx_rate=get_object_or_404(FxRate, id=d["fx_rate"]) if d.get("fx_rate") else None,
            lines=lines, actor=request.user, deposit_pct=d.get("deposit_pct"),
            incoterm=d.get("incoterm"), payment_terms=d.get("payment_terms"),
            required_ship_date=d.get("required_ship_date"), eta=d.get("eta"))
        return Response(PurchaseOrderSerializer(self.get_queryset().get(id=po.id)).data,
                        status=201)

    @extend_schema(tags=["Fulfillment · Purchase Orders"], summary="PO as PDF",
                   responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        from django.http import HttpResponse

        from .pdf import render_po_pdf
        po = self.get_object()
        resp = HttpResponse(render_po_pdf(po), content_type="application/pdf")
        resp["Content-Disposition"] = f'inline; filename="{po.code}.pdf"'
        return resp

    @extend_schema(tags=["Fulfillment · Purchase Orders"],
                   summary="Email the PO (PDF attached) to the supplier",
                   request=SendPOSerializer, responses={200: PurchaseOrderSerializer})
    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        if not has_area_permission(request.user, "purchase_orders", "edit"):
            raise PermissionDenied("You lack 'edit' on purchase orders.")
        ser = SendPOSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        po = services.send_po(self.get_object().id, to_email=ser.validated_data["to"],
                              message=ser.validated_data["message"], actor=request.user)
        return Response(PurchaseOrderSerializer(self.get_queryset().get(id=po.id)).data)


@extend_schema_view(
    post=extend_schema(
        tags=["Fulfillment · Purchase Orders"], summary="Release escrow & issue PO (MOQ saga)",
        request=IssuePOSerializer,
        responses={201: PurchaseOrderSerializer}),
)
class IssuePOView(APIView):
    """MOQ-reached saga: release escrow + issue PO. Owner/Finance only."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, MoneyMovementPermission]

    def post(self, request):
        ser = IssuePOSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from apps.campaigns.models import Campaign
        get_object_or_404(Campaign, id=ser.validated_data["campaign_id"])
        po = services.release_and_issue_po(
            ser.validated_data["campaign_id"], request.user,
            allow_below_moq=ser.validated_data["allow_below_moq"],
            notify_buyers=ser.validated_data["notify_buyers"])
        return Response(PurchaseOrderSerializer(po).data, status=201)


@extend_schema_view(
    post=extend_schema(
        tags=["Fulfillment · Purchase Orders"], summary="Record a supplier payment",
        request=SupplierPaymentInputSerializer,
        responses={201: SupplierPaymentResponse}),
)
class RecordSupplierPaymentView(APIView):
    """Record an outbound supplier payment. Owner/Finance only."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, MoneyMovementPermission]

    def post(self, request, po_id):
        get_object_or_404(PurchaseOrder, id=po_id)
        ser = SupplierPaymentInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payment = services.record_supplier_payment(po_id, actor=request.user,
                                                    **ser.validated_data)
        return Response({"detail": "Supplier payment recorded.",
                         "payment_id": str(payment.id), "po_stage": payment.po.stage},
                        status=201)


@extend_schema_view(
    post=extend_schema(
        tags=["Fulfillment · Purchase Orders"], summary="Advance PO stage",
        request=AdvancePOStageSerializer,
        responses={200: PurchaseOrderSerializer}),
)
class AdvancePOStageView(APIView):
    """Move a PO forward through fulfillment stages. Requires shipments EDIT."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request, po_id):
        from apps.accounts.permissions import can_move_money
        po = get_object_or_404(PurchaseOrder, id=po_id)
        ser = AdvancePOStageSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        finance_step = (po.stage == "deposit_confirmed"
                        and ser.validated_data["to_stage"] == "in_production"
                        and can_move_money(request.user))
        if not (finance_step or has_area_permission(request.user, "purchase_orders", "edit")):
            raise PermissionDenied("You lack 'edit' on purchase orders.")
        po = services.advance_po_stage(po_id, ser.validated_data["to_stage"], request.user)
        return Response(PurchaseOrderSerializer(po).data)


from rest_framework import mixins  # noqa: E402

from .models import Shipment  # noqa: E402
from .serializers import (  # noqa: E402
    AdvanceStageSerializer,
    CreateShipmentSerializer,
    ExceptionSerializer,
    LastMileSerializer,
    ReceiveLineSerializer,
    ShipmentSerializer,
)


def _require_shipments_edit(user):
    if not has_area_permission(user, "shipments", "edit"):
        raise PermissionDenied("You lack 'edit' on shipments.")


class ShipmentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                      mixins.CreateModelMixin, viewsets.GenericViewSet):
    """List/retrieve (shipments view) + create (shipments create -> Ops)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "shipments"
    serializer_class = ShipmentSerializer

    def get_queryset(self):
        from django.db.models import Count, IntegerField, OuterRef, Subquery
        from django.db.models.functions import Coalesce

        from apps.orders.models import Order
        delivered = (Order.objects.filter(shipment_id=OuterRef("pk"), status="delivered")
                     .values("shipment_id").annotate(n=Count("id")).values("n"))
        return (Shipment.objects.prefetch_related(
            "lines__purchase_order__supplier", "lines__campaign", "events", "costs")
            .annotate(delivered_order_count=Coalesce(
                Subquery(delivered, output_field=IntegerField()), 0))
            .order_by("-created_at"))

    @extend_schema(tags=["Fulfillment · Shipments"], summary="Set per-stage estimates",
                   description="Merge {stage: YYYY-MM-DD}; null/'' removes a stage. The "
                               "'delivered' estimate also becomes the shipment ETA.",
                   request=StageEstimatesSerializer, responses={200: ShipmentSerializer})
    @action(detail=True, methods=["put"])
    def estimates(self, request, pk=None):
        _require_shipments_edit(request.user)
        ser = StageEstimatesSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.set_stage_estimates(self.get_object().id, ser.validated_data["estimates"])
        return Response(ShipmentSerializer(self.get_queryset().get(pk=pk)).data)

    @extend_schema(tags=["Fulfillment · Shipments"],
                   summary="Record a freight / duty bill (true-up)",
                   request=ShipmentCostInputSerializer, responses={201: ShipmentSerializer})
    @action(detail=True, methods=["post"])
    def costs(self, request, pk=None):
        from apps.accounts.permissions import ensure_can_move_money
        ensure_can_move_money(request.user)
        ser = ShipmentCostInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.record_shipment_cost(self.get_object().id, actor=request.user,
                                      **ser.validated_data)
        return Response(ShipmentSerializer(self.get_queryset().get(pk=pk)).data, status=201)

    @extend_schema(tags=["Fulfillment · Shipments"],
                   summary="Preview the buyer message for a stage",
                   parameters=[OpenApiParameter("stage", OpenApiTypes.STR,
                                                OpenApiParameter.QUERY, required=True),
                               OpenApiParameter("language", OpenApiTypes.STR,
                                                OpenApiParameter.QUERY)])
    @action(detail=True, methods=["get"], url_path="message-preview")
    def message_preview(self, request, pk=None):
        from apps.notifications.engine import preview_shipment_message
        stage = request.query_params.get("stage") or ""
        if stage not in enums.ShipStage.values:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"stage": "Unknown stage."})
        return Response(preview_shipment_message(
            self.get_object(), stage, language=request.query_params.get("language", "en")))

    @extend_schema(tags=["Fulfillment · Shipments"], summary="Bulk tracking import",
                   description="JSON {rows: [...]} or a CSV upload in 'file' with columns "
                               "code,stage,stage_date,new_eta,eta,note. Rows apply "
                               "independently; the response reports each row.",
                   request=ImportTrackingSerializer)
    @action(detail=False, methods=["post"], url_path="import-tracking")
    def import_tracking(self, request):
        _require_shipments_edit(request.user)
        upload = request.FILES.get("file")
        if upload is not None:
            import csv
            import io
            text = upload.read().decode("utf-8-sig")
            rows = [{k.strip(): (v or "").strip() for k, v in r.items() if k}
                    for r in csv.DictReader(io.StringIO(text))]
            channels = request.data.getlist("notify_channels") if hasattr(
                request.data, "getlist") and "notify_channels" in request.data else None
        else:
            ser = ImportTrackingSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            rows = ser.validated_data.get("rows") or []
            channels = ser.validated_data.get("notify_channels")
        results = services.import_tracking(rows, request.user, notify_channels=channels)
        summary = {k: sum(1 for r in results if r["status"] == k)
                   for k in ("updated", "unchanged", "error")}
        return Response({"summary": summary, "results": results})
    filterset_fields = ["mode", "current_stage", "exception_flag"]
    search_fields = ["code"]

    @extend_schema(tags=["Fulfillment · Shipments"],
                   summary="Create a shipment from one or more POs",
                   request=CreateShipmentSerializer, responses={201: ShipmentSerializer})
    def create(self, request):
        ser = CreateShipmentSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        shipment = services.create_shipment(actor=request.user, **ser.validated_data)
        return Response(ShipmentSerializer(shipment).data, status=201)


@extend_schema_view(
    post=extend_schema(
        tags=["Fulfillment · Shipments"], summary="Advance shipment stage (fan-out)",
        request=AdvanceStageSerializer,
        responses={200: ShipmentSerializer}),
)
class AdvanceShipmentStageView(APIView):
    """Forward-only, idempotent, fan-out stage advance. Requires shipments EDIT
    (Warehouse can do this)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request, shipment_id):
        _require_shipments_edit(request.user)
        get_object_or_404(Shipment, id=shipment_id)
        ser = AdvanceStageSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        shipment = services.advance_stage(shipment_id, actor=request.user,
                                          **ser.validated_data)
        return Response(ShipmentSerializer(shipment).data)


@extend_schema_view(
    post=extend_schema(
        tags=["Fulfillment · Shipments"], summary="Receive a PO line (short-ship check)",
        request=ReceiveLineSerializer,
        responses={200: ReceiveLineResponse}),
)
class ReceiveShipmentLineView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request, line_id):
        _require_shipments_edit(request.user)
        from .models import ShipmentLine
        get_object_or_404(ShipmentLine, id=line_id)
        ser = ReceiveLineSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        line = services.receive_line(line_id, ser.validated_data["units_received"],
                                     actor=request.user, note=ser.validated_data["note"])
        return Response({"id": str(line.id), "units": line.units,
                         "units_received": line.units_received,
                         "discrepancy_note": line.discrepancy_note})


@extend_schema_view(
    post=extend_schema(
        tags=["Fulfillment · Shipments"], summary="Flag/clear a shipment exception",
        request=ExceptionSerializer,
        responses={200: ShipmentSerializer}),
)
class ShipmentExceptionView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request, shipment_id):
        _require_shipments_edit(request.user)
        get_object_or_404(Shipment, id=shipment_id)
        ser = ExceptionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        shipment = services.set_exception(shipment_id, flagged=ser.validated_data["flagged"],
                                          note=ser.validated_data["note"], actor=request.user)
        return Response(ShipmentSerializer(shipment).data)


@extend_schema_view(
    post=extend_schema(
        tags=["Fulfillment · Shipments"], summary="Book last-mile delivery",
        request=LastMileSerializer,
        responses={201: LastMileResponseSerializer}),
)
class BookLastMileView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request, shipment_id):
        _require_shipments_edit(request.user)
        get_object_or_404(Shipment, id=shipment_id)
        ser = LastMileSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        bookings = services.book_last_mile(shipment_id, actor=request.user,
                                           **ser.validated_data)
        return Response({"id": str(bookings[0].id), "courier": bookings[0].courier,
                         "booking_ids": [str(b.id) for b in bookings]}, status=201)


@extend_schema_view(
    get=extend_schema(
        tags=["Fulfillment · Purchase Orders"], summary="Preview the PO for a campaign",
        description="What issue/ would create, without writing anything: next PO code, "
                    "lines at supplier cost, freight + duty estimate, funds to release "
                    "and gross margin (net of VAT and delivery income).",
        parameters=[OpenApiParameter("campaign_id", OpenApiTypes.UUID,
                                     OpenApiParameter.QUERY, required=True)],
        responses={200: POPreviewResponse}),
)
class POPreviewView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def get(self, request):
        if not has_area_permission(request.user, "purchase_orders", "view"):
            raise PermissionDenied("You lack 'view' on purchase orders.")
        from django.core.exceptions import ValidationError as DjangoValidationError

        from apps.campaigns.models import Campaign
        cid = request.query_params.get("campaign_id")
        if not cid:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"campaign_id": "This query parameter is required."})
        try:
            campaign = get_object_or_404(
                Campaign.objects.select_related("product", "fx_rate"), id=cid)
        except DjangoValidationError as exc:   # not a UUID
            from rest_framework.exceptions import NotFound
            raise NotFound("No such campaign.") from exc
        return Response(services.po_preview(campaign))


class CourierViewSet(viewsets.ModelViewSet):
    """Courier directory. Reads need shipments view; writes shipments create/edit.
    The list is unpaginated and, unless ?all=true, shows active couriers only."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "shipments"
    serializer_class = CourierSerializer
    pagination_class = None

    def get_queryset(self):
        qs = Courier.objects.all()
        if self.action == "list" and self.request.query_params.get("all") != "true":
            qs = qs.filter(is_active=True)
        return qs



class ShipmentBuyerNotesView(APIView):
    """PATCH fulfillment/shipments/{id}/buyer-notes/ {buyer_note?, delay_note?} - text
    buyers see on tracking and order detail (keep it buyer-safe)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Fulfillment"], summary="Buyer-facing shipment notes", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def patch(self, request, shipment_id):
        if not has_area_permission(request.user, "shipments", "edit"):
            raise PermissionDenied("You lack 'edit' on shipments.")
        ship = get_object_or_404(Shipment, id=shipment_id)
        fields = []
        for k in ("buyer_note", "delay_note"):
            if k in (request.data or {}):
                setattr(ship, k, str(request.data[k] or "")[:2000])
                fields.append(k)
        if fields:
            ship.save(update_fields=[*fields, "updated_at"])
        return Response({"buyer_note": ship.buyer_note, "delay_note": ship.delay_note})
