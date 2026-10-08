"""
Finance API. Payouts (process/resolve/batch/sweep) require the hard money guard
(Owner/Finance). Reads use the refunds_payouts area (Ops can view, not move
money). Customers can cancel their own order while the campaign is still short.
"""
import django_filters
from datetime import timedelta

from django.utils import timezone
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
)
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import CustomerTokenAuthentication, StaffTokenAuthentication
from apps.accounts.permissions import (
    IsCustomer,
    IsStaff,
    MoneyMovementPermission,
    RoleAreaPermission,
)
from apps.campaigns.models import Campaign
from apps.common.responses import (
    CancelOrderResponse,
    FailRefundResponse,
    FeePostResponse,
    RefundBatchRunResponse,
)
from apps.orders.models import Order

from . import services
from .models import Refund, Transfer
from .serializers import (
    ApproveNumberSerializer,
    CancelOrderSerializer,
    CustomerRefundSerializer,
    OwnerSweepSerializer,
    ReconLineResolveSerializer,
    RefundSerializer,
    ResolveRefundSerializer,
    RunBatchSerializer,
    TransferSerializer,
)


class RefundFilter(django_filters.FilterSet):
    completed_after = django_filters.DateFilter(field_name="completed_at",
                                                lookup_expr="date__gte")
    id__in = django_filters.BaseInFilter(field_name="id", lookup_expr="in")
    awaiting_number_approval = django_filters.BooleanFilter(method="filter_awaiting")

    class Meta:
        model = Refund
        fields = ["status", "escalated", "order", "failure_code", "completed_after", "id__in",
                  "awaiting_number_approval"]

    def filter_awaiting(self, qs, name, value):
        if value is None:
            return qs
        return qs.exclude(pending_number="") if value else qs.filter(pending_number="")


class RefundViewSet(viewsets.ReadOnlyModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "refunds_payouts"
    serializer_class = RefundSerializer
    queryset = Refund.objects.select_related(
        "order", "order__customer", "order__campaign").order_by("-created_at")
    filterset_class = RefundFilter
    search_fields = ["code", "order__code", "order__customer__phone",
                     "order__customer__full_name"]

    @extend_schema(tags=["Finance · Refunds"], summary="Refund queue summary")
    @action(detail=False, methods=["get"])
    def summary(self, request):
        return Response(services.refunds_summary())




class TransferViewSet(viewsets.ReadOnlyModelViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "refunds_payouts"
    serializer_class = TransferSerializer
    queryset = Transfer.objects.order_by("-created_at")
    filterset_fields = ["purpose", "status"]


class _MoneyView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, MoneyMovementPermission]


@extend_schema_view(
    post=extend_schema(
        tags=["Finance · Refunds"], summary="Process a refund (Paystack Transfer)",
        request=None,
        responses={200: RefundSerializer}),
)
class ProcessRefundView(_MoneyView):
    def post(self, request, refund_id):
        _require_approve(request.user, "refunds_payouts")
        refund = get_object_or_404(Refund, id=refund_id)
        from . import approvals
        if approvals.needed(refund.amount, request.user):
            a = approvals.request("refund", target_id=refund.id, target_ref=refund.code,
                                  amount=refund.amount, actor=request.user)
            return Response({"detail": "Waiting for a second approver.", "approval_id": str(a.id),
                             "status": "awaiting_approval"}, status=202)
        refund = services.process_refund(refund_id, request.user)
        return Response(RefundSerializer(refund).data)


@extend_schema_view(
    post=extend_schema(
        tags=["Finance · Refunds"], summary="Check a processing refund with Paystack (missed webhook)",
        request=None, responses=OpenApiTypes.OBJECT),
)
class CheckRefundView(_MoneyView):
    def post(self, request, refund_id):
        get_object_or_404(Refund, id=refund_id)
        return Response(services.check_refund_with_paystack(refund_id))


@extend_schema_view(
    post=extend_schema(
        tags=["Finance · Refunds"], summary="Resolve a failed refund",
        request=ResolveRefundSerializer,
        responses={200: RefundSerializer}),
)
class ResolveRefundView(_MoneyView):
    def post(self, request, refund_id):
        target = get_object_or_404(Refund, id=refund_id)
        ser = ResolveRefundSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        from . import approvals
        if ser.validated_data["resolution"] == "store_credit" and approvals.needed(target.amount, request.user):
            a = approvals.request("store_credit", target_id=target.id, target_ref=target.code,
                                  amount=target.amount, actor=request.user,
                                  payload={"note": ser.validated_data.get("note", "")})
            return Response({"detail": "Waiting for a second approver.", "approval_id": str(a.id),
                             "status": "awaiting_approval"}, status=202)
        refund = services.resolve_refund(
            refund_id, ser.validated_data["resolution"], request.user,
            new_number=ser.validated_data.get("new_number", ""),
            note=ser.validated_data.get("note", ""))
        return Response(RefundSerializer(refund).data)


@extend_schema_view(
    post=extend_schema(
        tags=["Finance · Refunds"], summary="Run the queued-refund payout batch",
        request=None,
        responses={201: RefundBatchRunResponse}),
)
class RunRefundBatchView(_MoneyView):
    def post(self, request):
        _require_approve(request.user, "refunds_payouts")
        ser = RunBatchSerializer(data=request.data or {})
        ser.is_valid(raise_exception=True)
        batch = services.run_refund_batch(request.user,
                                          notify_buyers=ser.validated_data["notify_buyers"])
        return Response({"batch_id": str(batch.id), "count": batch.count,
                         "total_amount": str(batch.total_amount)}, status=201)


@extend_schema_view(
    post=extend_schema(
        tags=["Finance · Payouts"], summary="Sweep Paystack balance to the bank",
        request=OwnerSweepSerializer,
        responses={201: TransferSerializer}),
)
class OwnerSweepView(_MoneyView):
    def post(self, request):
        ser = OwnerSweepSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        transfer = services.owner_sweep(ser.validated_data["amount"], request.user,
                                        fee=ser.validated_data["fee"])
        return Response(TransferSerializer(transfer).data, status=201)


@extend_schema_view(
    post=extend_schema(
        tags=["Finance · Refunds"], summary="Manually fail a campaign and refund holds",
        request=None,
        responses={201: FailRefundResponse}),
)
class FailAndRefundCampaignView(_MoneyView):
    """Manually fail a campaign and refund every held order. Admin-decided -
    nothing auto-refunds; the admin may instead proceed below MOQ."""
    def post(self, request, campaign_id):
        campaign = Campaign.objects.filter(id=campaign_id).first()
        if not campaign:
            from rest_framework.exceptions import NotFound
            raise NotFound("No such campaign.")
        reason = (request.data or {}).get("failure_reason", "")
        valid = dict(Campaign._meta.get_field("failure_reason").choices)
        if reason and reason not in valid:
            from rest_framework.exceptions import ValidationError
            raise ValidationError({"failure_reason": f"Use one of: {', '.join(valid)}."})
        if reason:
            campaign.failure_reason = reason
            campaign.save(update_fields=["failure_reason", "updated_at"])
        refunds = services.refund_failed_campaign(campaign, actor=request.user)
        return Response({"detail": "Campaign failed; refunds queued.",
                         "refunds": len(refunds)}, status=201)


@extend_schema_view(
    post=extend_schema(
        tags=["Shop · Orders"], summary="Cancel own order (queues refund)",
        request=CancelOrderSerializer,
        responses={201: CancelOrderResponse}),
)
class CustomerCancelOrderView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    def post(self, request, order_id):
        ser = CancelOrderSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        # someone else's order is indistinguishable from a missing one
        from django.db import transaction as _tx

        from apps.campaigns.models import Campaign
        from apps.common.errors import api_error
        with _tx.atomic():
            order = get_object_or_404(Order.objects.select_related("campaign", "customer"),
                                      id=order_id, customer=request.user)
            c = Campaign.objects.select_for_update().get(id=order.campaign_id)
            if c.status == "target_met" or order.escrow_state != "held" or \
                    order.status != "awaiting_moq":
                return api_error("cancel_closed", "This order can't be cancelled any more - the "
                                 "campaign reached its minimum order.", 409)
            from . import cancellations
            if cancellations.window().total_seconds() > 0:
                # "Undo cancel": nothing happens until the window passes.
                until = cancellations.request(order, ser.validated_data["reason"], ser.validated_data["to_wallet"])
                return Response({"detail": "Cancelling - you can undo this for a few minutes.",
                                 "undo_until": until.isoformat(), "refund_code": None}, status=202)
            refund = services.cancel_order(order, request.user, reason=ser.validated_data["reason"],
                                           to_wallet=ser.validated_data["to_wallet"])
        detail = ("Order cancelled; refunded to your Ekatostore wallet." if refund.status == "completed"
                  else "Order cancelled; refund on its way." if not refund.held_for_review
                  else "Order cancelled; refund being reviewed.")
        return Response({"detail": detail, "refund_code": refund.code}, status=201)


class CustomerUndoCancelView(APIView):
    """Undo a cancellation within its window (before anything has happened)."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Orders"], summary="Undo cancel", request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request, order_id):
        from apps.common.errors import api_error

        from . import cancellations
        order = get_object_or_404(Order, id=order_id, customer=request.user)
        if not cancellations.undo(order):
            return api_error("undo_closed", "Too late to undo - the cancellation has gone through.", 409)
        return Response({"detail": "Cancellation undone. Your order is still on."})


from rest_framework import mixins  # noqa: E402

from .models import ReconciliationLine, ReconciliationRun, Settlement  # noqa: E402
from .serializers import (  # noqa: E402
    ReconcileInputSerializer,
    ReconciliationRunSerializer,
    SettlementInputSerializer,
    SettlementSerializer,
)


@extend_schema_view(
    post=extend_schema(
        tags=["Finance · Reconciliation"], summary="Recognise Paystack collection fees",
        request=None,
        responses={200: FeePostResponse}),
)
class PostFeesView(_MoneyView):
    """Recognise Paystack collection fees into the ledger. Owner/Finance."""

    def post(self, request):
        posted, total = services.post_collection_fees(actor=request.user)
        return Response({"detail": "Collection fees posted.",
                         "posted": posted, "total": str(total)})


class SettlementViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                        viewsets.GenericViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "ledger_finance"
    serializer_class = SettlementSerializer
    queryset = Settlement.objects.order_by("-settled_at")

    def create(self, request):
        ser = SettlementInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = services.record_settlement(actor=request.user, **ser.validated_data)
        return Response(SettlementSerializer(obj).data, status=201)


class ReconciliationViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                            mixins.CreateModelMixin, viewsets.GenericViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "ledger_finance"
    serializer_class = ReconciliationRunSerializer
    queryset = ReconciliationRun.objects.prefetch_related("lines").order_by("-created_at")

    @extend_schema(tags=["Finance · Reconciliation"],
                   summary="Run a reconciliation against a statement",
                   request=ReconcileInputSerializer,
                   responses={201: ReconciliationRunSerializer})
    def create(self, request):
        ser = ReconcileInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        run = services.reconcile(actor=request.user, provider=d["provider"],
                                 statement_date=d["statement_date"],
                                 statement_lines=d["lines"])
        return Response(ReconciliationRunSerializer(run).data, status=201)

    @extend_schema(tags=["Finance · Reconciliation"],
                   summary="Accept a reconciliation (all mismatches resolved)",
                   request=None, responses={200: ReconciliationRunSerializer})
    @action(detail=True, methods=["post"])
    def accept(self, request, pk=None):
        _require_approve(request.user, "ledger_finance")
        run = services.accept_reconciliation(self.get_object().id, request.user)
        return Response(ReconciliationRunSerializer(run).data)


@extend_schema_view(post=extend_schema(
    tags=["Finance · Reconciliation"], summary="Resolve one reconciliation line",
    request=ReconLineResolveSerializer))
class ResolveReconLineView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request, line_id):
        from apps.accounts.permissions import has_area_permission
        if not has_area_permission(request.user, "ledger_finance", "edit"):
            raise PermissionDenied("You lack 'edit' on ledger & finance.")
        get_object_or_404(ReconciliationLine, id=line_id)
        ser = ReconLineResolveSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        line = services.resolve_recon_line(line_id, actor=request.user, **ser.validated_data)
        from .serializers import ReconciliationLineSerializer
        return Response(ReconciliationLineSerializer(line).data)


class CustomerRefundViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                            viewsets.GenericViewSet):
    """The buyer's own refunds, and taking store credit instead of a payout."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    serializer_class = CustomerRefundSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):   # API docs: no signed-in buyer to filter by
            return Refund.objects.none()
        return (Refund.objects.filter(order__customer=self.request.user)
                .select_related("order__campaign").order_by("-created_at"))

    @extend_schema(tags=["Shop · Refunds"], summary="Take store credit instead",
                   request=None, responses={200: CustomerRefundSerializer})
    @extend_schema(tags=["Shop · Refunds"], summary="Refund receipt (PDF) - completed refunds only",
                   responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path="receipt/pdf")
    def receipt_pdf(self, request, pk=None):
        from django.http import HttpResponse

        from apps.common.errors import api_error

        from .refund_receipt import build
        refund = self.get_object()
        if refund.status != "completed":
            return api_error("not_completed", "The receipt is ready once the refund has been paid.", 409)
        body, name = build(refund)
        resp = HttpResponse(body, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
        return resp

    @action(detail=True, methods=["post"], url_path="accept-store-credit")
    def accept_store_credit(self, request, pk=None):
        refund = services.customer_accept_store_credit(self.get_object().id, request.user)
        request.user.refresh_from_db(fields=["wallet_balance"])
        from apps.engagement import support
        for t in refund.support_threads.all():
            support.post_event(t, f"Refund {refund.code} taken as store credit · "
                                  f"GHS {refund.amount:,.2f} added to your wallet")
        return Response({**CustomerRefundSerializer(refund).data,
                         "wallet_balance": str(request.user.wallet_balance)})


@extend_schema_view(post=extend_schema(
    tags=["Finance · Refunds"], summary="Owner: approve / reject a typed-in payout number",
    request=ApproveNumberSerializer, responses={200: RefundSerializer}))
class ApproveRefundNumberView(_MoneyView):
    def post(self, request, refund_id):
        get_object_or_404(Refund, id=refund_id)
        ser = ApproveNumberSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        refund = services.approve_pending_number(refund_id, request.user,
                                                 **ser.validated_data)
        return Response(RefundSerializer(refund).data)



def _require_approve(user, area):
    from apps.accounts.permissions import has_area_permission
    if not has_area_permission(user, area, "approve"):
        raise PermissionDenied(f"You lack 'approve' on {area.replace('_', ' ')}.")


class MoneyApprovalViewSet(viewsets.ViewSet):
    """Second approvals: list, approve, reject (a different person from the requester)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @staticmethod
    def _row(a):
        return {"id": str(a.id), "kind": a.kind, "kind_label": a.get_kind_display(), "target_id": str(a.target_id),
                "target_ref": a.target_ref, "amount": str(a.amount), "status": a.status, "note": a.note,
                "requested_by": {"id": str(a.requested_by_id), "name": a.requested_by.full_name or a.requested_by.email},
                "decided_by": ({"id": str(a.decided_by_id), "name": a.decided_by.full_name or a.decided_by.email}
                               if a.decided_by_id else None),
                "created_at": a.created_at.isoformat(),
                "decided_at": a.decided_at.isoformat() if a.decided_at else None}

    @extend_schema(tags=["Finance · Approvals"], summary="Second approvals (filter: status)",
                   responses=OpenApiTypes.OBJECT)
    def list(self, request):
        from apps.accounts.permissions import has_area_permission

        from .models import MoneyApproval
        if not has_area_permission(request.user, "refunds_payouts", "view"):
            raise PermissionDenied("You lack 'view' on refunds payouts.")
        qs = MoneyApproval.objects.select_related("requested_by", "decided_by")
        st = request.query_params.get("status", "pending")
        if st != "all":
            qs = qs.filter(status=st)
        return Response([self._row(a) for a in qs[:200]])

    def _decide(self, request, pk, approve):
        from . import approvals
        a = approvals.decide(pk, request.user, approve=approve, note=str((request.data or {}).get("note", "")))
        return Response(self._row(a))

    @extend_schema(tags=["Finance · Approvals"], summary="Approve (runs the action)", request=OpenApiTypes.OBJECT,
                   responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        return self._decide(request, pk, True)

    @extend_schema(tags=["Finance · Approvals"], summary="Reject", request=OpenApiTypes.OBJECT,
                   responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        return self._decide(request, pk, False)


class DailyReportView(APIView):
    """Ops: one day's money in / out / settled, and what needs a person."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Finance · Reports"], summary="Daily reconciliation report (?date=YYYY-MM-DD)",
                   responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from datetime import date as _date

        from apps.accounts.permissions import has_area_permission
        if not has_area_permission(request.user, "ledger_finance", "view"):
            raise PermissionDenied("You lack 'view' on ledger finance.")
        try:
            day = _date.fromisoformat(request.query_params.get("date") or "")
        except ValueError:
            day = (timezone.localdate() - timedelta(days=1))
        return Response(services.daily_report(day))


class DisputeListView(APIView):
    """Ops: Paystack disputes with each order's proof of delivery."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(tags=["Finance · Disputes"], summary="Disputes (open first)", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from apps.accounts.permissions import has_area_permission

        from .models import PaystackDispute
        if not has_area_permission(request.user, "ledger_finance", "view"):
            raise PermissionDenied("You lack 'view' on ledger finance.")
        rows = []
        for d in PaystackDispute.objects.select_related("order", "order__handed_over_by").order_by("resolved_at", "-created_at")[:200]:
            o = d.order
            rows.append({"id": str(d.id), "paystack_id": d.paystack_id, "amount": f"{d.amount:.2f}", "status": d.status,
                         "category": d.category, "resolution": d.resolution,
                         "respond_by": d.respond_by.isoformat() if d.respond_by else None,
                         "resolved_at": d.resolved_at.isoformat() if d.resolved_at else None,
                         "order": ({"id": str(o.id), "code": o.code, "status": o.status,
                                    "delivered_at": o.delivered_at.isoformat() if o.delivered_at else None,
                                    "handed_over_at": o.handed_over_at.isoformat() if o.handed_over_at else None,
                                    "handed_over_by": (o.handed_over_by.full_name or o.handed_over_by.email)
                                    if o.handed_over_by_id else None} if o else None)})
        return Response(rows)

