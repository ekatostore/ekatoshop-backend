"""
Orders API: customer checkout + reads, admin management, and the Paystack webhook.

Escrow moves only through services (ledger postings); the webhook is signature-
verified and deduped; customers see only their own orders via a customer-safe
serializer (no supplier/margin/internal fields).
"""
import json
from decimal import Decimal

import django_filters
from django.db import IntegrityError
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework.exceptions import PermissionDenied
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from apps.common.negotiation import FileDownloadNegotiation
from apps.common.throttles import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.auth import CustomerTokenAuthentication, StaffTokenAuthentication
from apps.accounts.permissions import IsCustomer, IsStaff, RoleAreaPermission
from apps.common.errors import api_error
from apps.common.responses import (
    CancelOrderResponse,
    CheckoutResponse,
    DetailResponse,
    OrderTrackingResponse,
    RecordPaymentResponse,
)
from apps.common.text import phone_fragment

from . import enums, paystack, services
from .models import Order, Payment, PaystackWebhookEvent
from .serializers import (
    AdminOrderSerializer,
    OrderTrackingOut,
    ChangeQuantityResponse,
    ChangeQuantitySerializer,
    CheckoutSerializer,
    CustomerOrderSerializer,
    HoldSerializer,
    OrderFacetsResponse,
    PayAgainSerializer,
    QuoteSerializer,
    RecordManualPaymentSerializer,
    StaffCancelSerializer,
)


class ShopOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                       viewsets.GenericViewSet):
    """Customer: place an order (create=checkout) and view own orders."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    serializer_class = CustomerOrderSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Order.objects.none()
        return (Order.objects.filter(customer=self.request.user)
                .select_related("campaign", "chosen_tier", "review").order_by("-created_at"))

    def _payload(self, order, payment, init=None):
        from . import payments as pay_flow
        pay = pay_flow.payment_payload(payment) if payment else None
        if pay is not None:
            pay.setdefault("access_code", (init or {}).get("access_code")
                           or getattr(payment, "paystack_access_code", None))
            pay.setdefault("authorization_url", (init or {}).get("authorization_url"))
            pay["legacy_status"] = payment.status
        return {"order": CustomerOrderSerializer(order).data, "payment": pay}

    @extend_schema(
        tags=["Shop · Orders"], summary="Checkout / place an order",
        description=("The server picks the tier (current band) and computes the delivery fee. "
                     "method: card (inline popup access_code) · momo (in-app prompt; poll "
                     "shop/payments/{reference}/) · saved_card · transfer (Pay with Transfer). "
                     "Omit method for the legacy hosted redirect. 409 tier_changed / "
                     "quote_changed carry the new price."),
        request=CheckoutSerializer,
        parameters=[OpenApiParameter("Idempotency-Key", OpenApiTypes.STR,
                                     OpenApiParameter.HEADER, required=False)],
        responses={201: CheckoutResponse, 200: CheckoutResponse})
    def create(self, request):
        from apps.campaigns.models import Campaign
        from apps.engagement.models import CustomerAddress

        from . import payments as pay_flow
        from . import pricing
        ser = CheckoutSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = dict(ser.validated_data)
        campaign = get_object_or_404(Campaign, id=d["campaign_id"])
        key = request.headers.get("Idempotency-Key", "")
        if key:  # replay -> return the original order, never a duplicate
            existing = Order.objects.filter(customer=request.user, client_request_key=key).first()
            if existing:
                pay = existing.payments.order_by("-created_at").first()
                return Response(self._payload(existing, pay), status=status.HTTP_200_OK)
        address = (get_object_or_404(CustomerAddress, id=d["address_id"], customer=request.user)
                   if d.get("address_id") else None)
        ship_to = d.get("ship_to") or {}
        if ship_to.get("pickup"):                       # collect from the warehouse
            from .delivery import pickup_ship_to
            who = {k: ship_to.get(k, "") for k in ("recipient_name", "phone")}
            address, ship_to = None, {**pickup_ship_to(), **who}
        if d.get("region") and not address:
            ship_to = {**ship_to, "region": d["region"]}
        if not address and not ship_to.get("region"):
            return api_error("delivery_required",
                             "Choose a saved address or a delivery region.", 400)
        from apps.accounts.stepup import needs_step_up
        if needs_step_up(request.user, request.auth, address=address, use_wallet=d.get("use_wallet", False)):
            return api_error("step_up_required", "For your safety, confirm it's you with a code sent to your phone.", 403)
        if d.get("expected_total") is not None:
            q = pricing.quote(campaign=campaign, quantity=d["quantity"], customer=request.user,
                              address=address, ship_to=ship_to, use_wallet=d.get("use_wallet", False))
            if Decimal(q["total"]) != d["expected_total"]:
                return api_error("quote_changed", "The price changed. Check the new total.",
                                 status.HTTP_409_CONFLICT, quote=q)
        method = d.pop("method", None)
        extra = {k: d.pop(k, None) for k in ("phone", "provider", "authorization_id")}
        for k in ("campaign_id", "address_id", "region", "expected_total", "delivery_fee"):
            d.pop(k, None)
        d["ship_to"] = ship_to
        try:
            order, payment = services.checkout(customer=request.user, campaign_id=campaign.id,
                                               client_request_key=key, address=address, **d)
        except pricing.TierChanged as exc:
            return api_error("tier_changed", f"The price just changed to "
                             f"GHS {exc.tier.unit_price_ghs:,.2f}.", status.HTTP_409_CONFLICT,
                             current_tier={"id": str(exc.tier.id), "label": exc.tier.label,
                                           "unit_price_ghs": str(exc.tier.unit_price_ghs)})
        except IntegrityError:  # concurrent same-key submit lost the race
            existing = Order.objects.filter(customer=request.user, client_request_key=key).first()
            pay = existing.payments.order_by("-created_at").first()
            return Response(self._payload(existing, pay), status=status.HTTP_200_OK)
        init = None
        if payment.status != enums.PaymentStatus.SUCCEEDED and payment.amount > 0:
            if method:
                payment = pay_flow.start_attempt(
                    order, method=method, phone=extra["phone"] or None,
                    provider=extra["provider"], saved_card_id=extra["authorization_id"],
                    payment=payment)
            else:
                init = services.init_paystack(payment, email=request.user.email)
        return Response(self._payload(order, payment, init), status=status.HTTP_201_CREATED)

    @extend_schema(tags=["Shop · Orders"], summary="Pay again on an unpaid order",
                   description="New attempt on the same order (resend prompt, other method). "
                               "Only while unpaid and the price hold is valid.",
                   request=PayAgainSerializer)
    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        from . import payments as pay_flow
        order = self.get_object()
        ser = PayAgainSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        if d.get("purpose", "order") == "delivery":
            from .shipto import start_delivery_topup
            return start_delivery_topup(order, d, view=self)
        if order.status == enums.OrderStatus.CANCELLED or \
                order.escrow_state != enums.EscrowState.PENDING:
            return api_error("order_not_payable", "This order is already paid or cancelled.", 409)
        if order.price_held_until and order.price_held_until < timezone.now():
            return api_error("price_hold_expired",
                             "The price hold expired. Start again to get today's price.", 409)
        payment = pay_flow.start_attempt(order, method=d["method"], phone=d.get("phone") or None,
                                         provider=d.get("provider"),
                                         saved_card_id=d.get("authorization_id"))
        return Response(self._payload(order, payment))

    def filter_queryset(self, queryset):
        from .buyer import group_filter
        return group_filter(super().filter_queryset(queryset),
                            self.request.query_params.get("group"))

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "detail": self.action == "retrieve"}

    @extend_schema(tags=["Shop · Orders"], summary="Order shipment tracking",
                   responses=OrderTrackingOut)
    @action(detail=True, methods=["get"])
    def tracking(self, request, pk=None):
        from .buyer import tracking
        return Response(tracking(self.get_object()))

    @extend_schema(tags=["Shop · Orders"], summary="Tab counts for My orders")
    @action(detail=False, methods=["get"])
    def counts(self, request):
        from .buyer import counts
        return Response(counts(request.user))

    @extend_schema(tags=["Shop · Orders"], summary="Receipt (JSON)")
    @action(detail=True, methods=["get"])
    def receipt(self, request, pk=None):
        from .buyer import receipt
        o = self.get_object()
        if o.escrow_state == enums.EscrowState.PENDING:
            return api_error("not_paid", "There's no receipt until the order is paid.", 409)
        return Response(receipt(o))

    @extend_schema(tags=["Shop · Orders"], summary="Receipt (PDF)")
    @action(detail=True, methods=["get"], url_path="receipt/pdf", content_negotiation_class=FileDownloadNegotiation)
    def receipt_pdf(self, request, pk=None):
        from django.http import HttpResponse

        from .buyer import receipt_pdf
        o = self.get_object()
        if o.escrow_state == enums.EscrowState.PENDING:
            return api_error("not_paid", "There's no receipt until the order is paid.", 409)
        body, name = receipt_pdf(o)
        resp = HttpResponse(body, content_type="application/pdf")
        resp["Content-Disposition"] = f'attachment; filename="{name}"'
        return resp

    @extend_schema(tags=["Shop · Orders"], summary="Email me the receipt", request=None)
    @action(detail=True, methods=["post"], url_path="receipt/email")
    def receipt_email(self, request, pk=None):
        from django.conf import settings as dj_settings

        from apps.common import emails
        from apps.common.mailer import send_branded

        from .buyer import receipt, receipt_pdf
        o = self.get_object()
        c = request.user
        if not (c.email and c.email_verified):
            return api_error("email_unverified", "Confirm your email first.", 400)
        if o.escrow_state == enums.EscrowState.PENDING:
            return api_error("not_paid", "There's no receipt until the order is paid.", 409)
        body, name = receipt_pdf(o)
        order_url = f"{getattr(dj_settings, 'PUBLIC_SHOP_URL', '').rstrip('/')}/orders/{o.id}"
        send_branded(c.email, emails.receipt(c.full_name, o.code, receipt(o), order_url),
                     attachments=[(name, body, "application/pdf")], tags={"type": "receipt"})
        return Response({"detail": "Receipt sent.", "sent_to": c.email})

    @extend_schema(tags=["Shop · Orders"], summary="Change the delivery address before dispatch")
    @action(detail=True, methods=["patch"], url_path="ship-to")
    def ship_to(self, request, pk=None):
        from .shipto import change_ship_to
        d = request.data or {}
        return change_ship_to(self.get_object(), request.user, d.get("address_id"),
                              use_wallet=d.get("use_wallet", True) is not False)

    @extend_schema(tags=["Shop · Orders"], summary="Your review of a delivered order (GET) / write or edit it (PUT)",
                   request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get", "put"], url_path="review")
    def review(self, request, pk=None):
        from apps.engagement import reviews
        order = self.get_object()                       # only your own orders
        if request.method == "PUT":
            d = request.data or {}
            r = reviews.save_review(order, request.user, rating=d.get("rating"), body=d.get("body", ""),
                                    photos=d.get("photos") or [])
            return Response(reviews.own_review(r))
        existing = getattr(order, "review", None) if hasattr(order, "review") else None
        return Response({"can_review": reviews.can_review(order, request.user),
                         "review": reviews.own_review(existing) if existing else None})




@extend_schema_view(
    post=extend_schema(
        tags=["Webhooks"], summary="Paystack webhook (signed)",
        request=OpenApiTypes.OBJECT,
        responses={200: None, 400: DetailResponse}),
)
class PaystackWebhookView(APIView):
    """Public, signature-verified, idempotent Paystack webhook receiver."""
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "webhook"   # high, dedicated - not the 60/min anon bucket

    def post(self, request):
        raw = request.body
        sig = request.headers.get("x-paystack-signature", "")
        if not paystack.verify_signature(raw, sig):
            return Response({"detail": "Invalid signature."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            payload = json.loads(raw.decode())
        except ValueError:
            return Response({"detail": "Bad payload."}, status=status.HTTP_400_BAD_REQUEST)

        event = payload.get("event", "")
        data = payload.get("data", {}) or {}
        event_id = str(data.get("id") or data.get("reference") or "")
        if not event_id:
            return Response({"detail": "No event id."}, status=status.HTTP_400_BAD_REQUEST)

        obj, created = PaystackWebhookEvent.objects.get_or_create(
            paystack_event_id=event_id,
            defaults={"event_type": event, "signature_valid": True, "payload": payload})
        if not created and obj.processed_at:
            return Response(status=status.HTTP_200_OK)   # already handled

        if event == "charge.success" and str(data.get("reference", "")).startswith("vfy_"):
            from . import methods
            methods.verification_succeeded(data.get("reference"), data)
            payment = None
        elif event == "charge.success":
            payment = Payment.objects.filter(
                paystack_reference=data.get("reference")).first()
            if payment:
                from . import payments as pay_flow
                pay_flow.confirm_from_paystack(payment, data)    # amount + currency checked
                obj.related_payment = payment
        elif event in ("charge.dispute.create", "charge.dispute.remind", "charge.dispute.resolve"):
            from apps.finance import services as fin
            fin.record_dispute(event, data)
        elif event in ("refund.processed", "refund.failed"):
            from apps.finance import services as fin
            fin.paystack_refund_event(event, data)
        elif event in ("transfer.success", "transfer.failed", "transfer.reversed"):
            from apps.finance import services as fin
            ref = data.get("reference")
            if event == "transfer.success":
                fin.complete_refund(ref)
            else:
                fin.fail_refund(ref, reason=(data.get("gateway_response") or event))

        obj.processed_at = timezone.now()
        obj.save(update_fields=["related_payment", "processed_at", "updated_at"])
        return Response(status=status.HTTP_200_OK)


class AdminOrderFilter(django_filters.FilterSet):
    status__in = django_filters.BaseInFilter(field_name="status", lookup_expr="in")
    created_after = django_filters.DateFilter(field_name="created_at", lookup_expr="date__gte")
    created_before = django_filters.DateFilter(field_name="created_at", lookup_expr="date__lte")
    region = django_filters.CharFilter(method="filter_region")
    refund_open = django_filters.BooleanFilter(method="filter_refund_open")
    payment_status = django_filters.ChoiceFilter(
        choices=enums.PaymentStatus.choices, method="filter_payment_status")
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = Order
        fields = ["status", "status__in", "escrow_state", "campaign", "is_held",
                  "chosen_tier", "customer", "created_after", "created_before",
                  "region", "refund_open", "payment_status", "search"]

    def filter_region(self, qs, name, value):
        return qs.filter(ship_to_snapshot__region__iexact=value) if value else qs

    def filter_refund_open(self, qs, name, value):
        if value is None:
            return qs
        from apps.finance.models import Refund
        open_refund = Refund.objects.filter(
            order=OuterRef("pk"), status__in=["queued", "processing", "failed"])
        return qs.filter(Exists(open_refund)) if value else qs.exclude(Exists(open_refund))

    def filter_payment_status(self, qs, name, value):
        if not value:
            return qs
        return qs.filter(Exists(Payment.objects.filter(order=OuterRef("pk"), status=value)))

    def filter_search(self, qs, name, value):
        value = (value or "").strip()
        if not value:
            return qs
        cond = (Q(code__icontains=value) | Q(customer__full_name__icontains=value)
                | Q(customer__email__iexact=value)
                | Q(Exists(Payment.objects.filter(order=OuterRef("pk")).filter(
                    Q(provider_reference__iexact=value)
                    | Q(paystack_reference__iexact=value)))))
        frag = phone_fragment(value)
        if frag:
            cond |= Q(customer__phone__contains=frag)
        return qs.filter(cond)


class AdminOrderViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                        viewsets.GenericViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "orders_customers"
    serializer_class = AdminOrderSerializer
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = AdminOrderFilter
    ordering_fields = ["created_at", "total_amount", "quantity"]
    ordering = ["-created_at"]

    def get_queryset(self):
        from apps.finance.models import Refund
        from apps.fulfillment.models import PurchaseOrder, Shipment
        po = PurchaseOrder.objects.filter(campaign=OuterRef("campaign")).order_by("created_at")
        ship = Shipment.objects.filter(id=OuterRef("shipment_id"))
        refund = Refund.objects.filter(order=OuterRef("pk")).order_by("-created_at")
        return (Order.objects
                .select_related("customer", "campaign", "campaign__product", "chosen_tier")
                .prefetch_related("events__actor", "payments", "campaign__images",
                                  "campaign__product__media")
                .annotate(purchase_order_id=Subquery(po.values("id")[:1]),
                          po_code=Subquery(po.values("code")[:1]),
                          shipment_stage=Subquery(ship.values("current_stage")[:1]),
                          shipment_origin=Subquery(ship.values("route_origin")[:1]),
                          shipment_destination=Subquery(ship.values("route_destination")[:1]),
                          shipment_warehouse=Subquery(ship.values("warehouse_location")[:1]),
                          refund_id=Subquery(refund.values("id")[:1]),
                          refund_status=Subquery(refund.values("status")[:1]))
                .order_by("-created_at"))

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        ctx["with_notifications"] = self.action != "list"
        return ctx

    def _require(self, action_name):
        from apps.accounts.permissions import has_area_permission
        if not has_area_permission(self.request.user, self.required_area, action_name):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied(f"You lack '{action_name}' on orders.")

    @extend_schema(tags=["Orders (admin)"], summary="Tab counts for the order list",
                   description="Counts per status plus open refunds and held orders, "
                               "respecting every other filter on this endpoint "
                               "(status / status__in are ignored so each tab has a count).",
                   responses={200: OrderFacetsResponse})
    @action(detail=False, methods=["get"])
    def facets(self, request):
        params = request.query_params.copy()
        for k in ("status", "status__in", "page", "ordering"):
            params.pop(k, None)
        base = Order.objects.all()
        qs = AdminOrderFilter(params, queryset=base, request=request).qs
        by_status = dict(qs.order_by().values_list("status").annotate(n=Count("id")))
        refund_open = AdminOrderFilter({"refund_open": "true"}, queryset=qs).qs.count()
        return Response({"total": qs.count(), "by_status": by_status,
                         "refund_open": refund_open, "held": qs.filter(is_held=True).count()})

    @extend_schema(tags=["Orders (admin)"], summary="Hold / unhold an order",
                   request=HoldSerializer, responses={200: AdminOrderSerializer})
    @action(detail=True, methods=["post"])
    def hold(self, request, pk=None):
        self._require("edit")
        ser = HoldSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        services.set_hold(self.get_object(), held=d["held"], reason=d.get("reason", ""),
                          reason_code=d.get("reason_code", ""), note=d.get("note", ""),
                          notify_buyer=d.get("notify_buyer", False), actor=request.user)
        return Response(self.get_serializer(self.get_object()).data)

    @extend_schema(tags=["Orders (admin)"], summary="Record a manual payment",
                   request=RecordManualPaymentSerializer,
                   responses={201: RecordPaymentResponse})
    @action(detail=True, methods=["post"], url_path="record-payment")
    def record_payment(self, request, pk=None):
        self._require("edit")
        ser = RecordManualPaymentSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        order = self.get_object()
        from apps.finance import approvals
        amount = ser.validated_data.get("amount") or order.total_amount
        if approvals.needed(amount, request.user):
            d = dict(ser.validated_data)
            payload = {**d, "amount": str(d["amount"]) if d.get("amount") is not None else None,
                       "paid_at": d["paid_at"].isoformat() if d.get("paid_at") else None}
            a = approvals.request("manual_payment", target_id=order.id, target_ref=order.code,
                                  amount=amount, actor=request.user, payload=payload)
            return Response({"detail": "Waiting for a second approver.", "approval_id": str(a.id),
                             "status": "awaiting_approval"}, status=status.HTTP_202_ACCEPTED)
        payment = services.record_manual_payment(order, actor=request.user, **ser.validated_data)
        return Response({"detail": "Payment recorded.",
                         "payment_id": str(payment.id), "status": payment.status},
                        status=status.HTTP_201_CREATED)

    @extend_schema(tags=["Orders (admin)"], summary="Hand over: confirm the buyer's code (proof of delivery)",
                   request=None, responses={200: None})
    @action(detail=True, methods=["post"], url_path="hand-over")
    def hand_over(self, request, pk=None):
        from apps.accounts.permissions import has_area_permission
        if not (has_area_permission(request.user, "shipments", "edit")
                or has_area_permission(request.user, "orders_customers", "edit")):
            raise PermissionDenied("You can't hand orders over.")
        from .handover import hand_over
        o = hand_over(self.get_object().id, (request.data or {}).get("code", ""), request.user)
        return Response({"status": o.status, "delivered_at": o.delivered_at})

    @extend_schema(tags=["Orders (admin)"], summary="Cancel & refund (staff)",
                   request=StaffCancelSerializer, responses={201: CancelOrderResponse})
    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        self._require("edit")
        ser = StaffCancelSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        if d["refund_to"] == "wallet":
            # store credit is money movement (same bar as resolving a refund to credit)
            from apps.accounts.permissions import ensure_can_move_money
            ensure_can_move_money(request.user)
        from apps.finance import services as fin
        refund = fin.staff_cancel_order(self.get_object(), request.user, reason=d["reason"],
                                        refund_to=d["refund_to"],
                                        notify_buyer=d["notify_buyer"])
        return Response({"detail": ("Order cancelled; wallet credited."
                                    if d["refund_to"] == "wallet"
                                    else "Order cancelled; refund queued."),
                         "refund_code": refund.code}, status=status.HTTP_201_CREATED)

    @extend_schema(
        tags=["Orders (admin)"], summary="Change order quantity",
        description=("Increase: returns a Paystack `payment_link` for the difference; the "
                     "extra units count only once it is paid. Decrease: queues a refund "
                     "for the difference (`refund_code`). Send an Idempotency-Key; a replay "
                     "returns the first response."),
        request=ChangeQuantitySerializer,
        parameters=[OpenApiParameter("Idempotency-Key", OpenApiTypes.STR,
                                     OpenApiParameter.HEADER, required=False)],
        responses={200: ChangeQuantityResponse})
    @action(detail=True, methods=["post"], url_path="change-quantity")
    def change_quantity(self, request, pk=None):
        self._require("edit")
        ser = ChangeQuantitySerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        order = self.get_object()
        key = (request.headers.get("Idempotency-Key") or "")[:80]
        result, replayed = services.change_quantity(
            order.id, quantity=ser.validated_data["quantity"], actor=request.user,
            idempotency_key=key)
        if replayed:
            return Response(result.response, status=result.status_code)

        response = result["response"]
        payment = result["payment"]
        order = result["order"]
        if payment is not None:
            try:
                init = services.init_paystack(payment, email=order.customer.email)
            except Exception:  # noqa: BLE001 - surface a clean error, undo the pending top-up
                import logging
                logging.getLogger("ekatostore.orders").exception("top-up init failed")
                payment.status = enums.PaymentStatus.FAILED
                payment.failure_reason = "Paystack initialize failed"
                payment.save(update_fields=["status", "failure_reason", "updated_at"])
                if result["record"] is not None:
                    result["record"].delete()
                return api_error("payment_init_failed",
                                 "Could not create the payment link; try again.", 502)
            response["payment_link"] = init.get("authorization_url")
            if result["record"] is not None:
                result["record"].response = response
                result["record"].save(update_fields=["response", "updated_at"])

        if ser.validated_data["notify_buyer"]:
            from apps.notifications import api as notif
            if payment is not None:
                step = (f"Pay GHS {payment.amount} for the extra unit(s) here: "
                        f"{response['payment_link']}")
            else:
                refund = result["refund"]
                step = (f"A refund of GHS {refund.amount} ({refund.code}) is on its way."
                        if refund and refund.amount > 0
                        else "The difference has been returned to your wallet.")
            notif.notify("quantity_changed", [notif.recipient(
                order.customer, {"order_code": order.code,
                                 "quantity": ser.validated_data["quantity"],
                                 "next_step": step},
                related_order_id=order.id)])
        return Response(response)



class QuoteView(APIView):
    """POST shop/checkout/quote/ - the one price the join sheet and checkout show.
    Public (region only) or signed in (address_id, use_wallet)."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Shop · Orders"], summary="Price quote", request=QuoteSerializer, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from apps.accounts.models import Customer
        from apps.campaigns.models import Campaign
        from apps.engagement.models import CustomerAddress

        from . import pricing
        ser = QuoteSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        campaign = get_object_or_404(Campaign.objects.prefetch_related("tiers"),
                                     id=d["campaign_id"])
        customer = request.user if isinstance(request.user, Customer) else None
        address = None
        if d.get("address_id"):
            if customer is None:
                return api_error("not_signed_in", "Sign in to use a saved address.", 401)
            address = get_object_or_404(CustomerAddress, id=d["address_id"], customer=customer)
        return Response(pricing.quote(campaign=campaign, quantity=d["quantity"], customer=customer,
                                      address=address, region=d.get("region") or None,
                                      ship_to=d.get("ship_to") or None,
                                      use_wallet=d.get("use_wallet", False)))


class ShopPaymentView(APIView):
    """GET shop/payments/{reference}/ - poll a payment attempt (every ~3 s)."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Orders"], summary="Payment attempt status", responses=OpenApiTypes.OBJECT)
    def get(self, request, reference):
        from . import payments as pay_flow
        payment = get_object_or_404(Payment.objects.select_related("order"),
                                    paystack_reference=reference, order__customer=request.user)
        return Response(pay_flow.payment_payload(pay_flow.refresh(payment)))


class ShopPaymentOtpView(APIView):
    """POST shop/payments/{reference}/otp/ {otp} - for send_otp MoMo charges."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Orders"], summary="Submit a MoMo OTP", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request, reference):
        from . import paystack as ps
        from . import payments as pay_flow
        payment = get_object_or_404(Payment.objects.select_related("order"),
                                    paystack_reference=reference, order__customer=request.user)
        otp = str((request.data or {}).get("otp", "")).strip()
        if not otp.isdigit():
            return api_error("invalid_otp", "Enter the code from your phone.", 400)
        if payment.status != enums.PaymentStatus.PENDING:
            return api_error("payment_not_pending", "This payment is no longer waiting.", 409)
        try:
            data = ps.submit_otp(otp=otp, reference=reference)
        except ps.PaystackError as exc:
            return api_error("otp_rejected", str(exc), 400)
        pay_flow.apply_charge_result(payment, data)
        payment.refresh_from_db()
        return Response(pay_flow.payment_payload(payment))


class SavedCardView(APIView):
    """GET shop/payment-methods/ (cards + verified MoMo wallets) · PATCH / DELETE
    shop/payment-methods/{id}/ ({is_default})."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Orders"], summary="My saved payment methods", responses=OpenApiTypes.OBJECT)
    def get(self, request, card_id=None):
        from . import methods
        return Response(methods.list_methods(request.user))

    @extend_schema(exclude=True)   # documented on payment-methods/{card_id}/ (SavedCardDetailView)
    def patch(self, request, card_id=None):
        from . import methods
        obj = methods.find(request.user, card_id)
        if obj is None:
            return api_error("not_found", "Unknown payment method.", 404)
        if (request.data or {}).get("is_default"):
            methods.set_default(request.user, obj)
        return Response(methods.list_methods(request.user))

    @extend_schema(exclude=True)   # documented on payment-methods/{card_id}/ (SavedCardDetailView)
    def delete(self, request, card_id=None):
        from . import methods
        obj = methods.find(request.user, card_id)
        if obj is None:
            return api_error("not_found", "Unknown payment method.", 404)
        obj.delete()
        return Response(status=204)


class SavedCardDetailView(SavedCardView):
    """payment-methods/{card_id}/ - the same view, documented separately so the two
    addresses get their own operation names (behaviour is SavedCardView's)."""

    @extend_schema(exclude=True)
    def get(self, request, card_id=None):
        return super().get(request, card_id)

    @extend_schema(tags=["Shop · Orders"], summary="Make a method the default", request=OpenApiTypes.OBJECT,
                   responses=OpenApiTypes.OBJECT, operation_id="shop_payment_method_set_default")
    def patch(self, request, card_id=None):
        return super().patch(request, card_id)

    @extend_schema(tags=["Shop · Orders"], summary="Remove a saved method", responses=OpenApiTypes.OBJECT,
                   operation_id="shop_payment_method_remove")
    def delete(self, request, card_id=None):
        return super().delete(request, card_id)


class AddMomoView(APIView):
    """POST shop/payment-methods/momo/ {phone, provider?} -> ₵1 prompt (refunded)."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    throttle_scope = "otp"

    def get_throttles(self):
        from apps.common.throttles import ScopedRateThrottle
        return [ScopedRateThrottle()]

    @extend_schema(tags=["Shop · Orders"], summary="Add a MoMo wallet (₵1 prompt, refunded)", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        from . import methods
        phone = str((request.data or {}).get("phone", "")).strip()
        if not phone:
            return Response({"phone": ["Enter the MoMo number."]}, status=400)
        v = methods.start_momo(request.user, phone, (request.data or {}).get("provider"))
        return Response(methods.verification_payload(v), status=201)


class AddCardView(APIView):
    """POST shop/payment-methods/card/ -> access_code for a ₵1 popup (refunded)."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Orders"], summary="Add a card (₵1 authorisation, refunded)",
                   request=None, responses=OpenApiTypes.OBJECT)
    def post(self, request):
        from . import methods
        return Response(methods.verification_payload(methods.start_card(request.user)),
                        status=201)


class MethodVerificationView(APIView):
    """GET shop/payment-methods/verifications/{reference}/ (poll) · POST …/otp/ {otp}"""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Orders"], summary="Poll a method verification", responses=OpenApiTypes.OBJECT)
    def get(self, request, reference):
        from . import methods
        from .models import MethodVerification
        v = get_object_or_404(MethodVerification, reference=reference, customer=request.user)
        return Response(methods.verification_payload(methods.refresh(v)))

    @extend_schema(tags=["Shop · Orders"], summary="Submit the MoMo OTP for a verification", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request, reference):
        from . import methods
        from . import paystack as ps
        from .models import MethodVerification
        v = get_object_or_404(MethodVerification, reference=reference, customer=request.user)
        otp = str((request.data or {}).get("otp", "")).strip()
        if not otp.isdigit():
            return api_error("invalid_otp", "Enter the code from your phone.", 400)
        try:
            data = ps.submit_otp(otp=otp, reference=reference)
        except ps.PaystackError as exc:
            return api_error("otp_rejected", str(exc), 400)
        methods._apply(v, data)
        v.refresh_from_db()
        return Response(methods.verification_payload(v))
