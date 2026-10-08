"""
Engagement API. Customer-facing (own data only): wallet, referrals, saved
campaigns, product requests, restock subscriptions. Admin: product-request
demand signals (campaigns area).
"""
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
)
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework import serializers as drf  # noqa: F401
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth import CustomerTokenAuthentication, StaffTokenAuthentication
from apps.accounts.permissions import IsCustomer, IsStaff, RoleAreaPermission
from apps.common.responses import (
    DetailResponse,
    PayoutLinkResponse,
    ReferralOverviewResponse,
    WalletResponse,
)
from apps.ledger import chart
from apps.ledger.models import JournalLine

from .models import ProductRequest, Referral, RestockSubscription, SavedCampaign
from .serializers import (
    StaffMessageInputSerializer,
    StartThreadSerializer,
    ProductRequestSerializer,
    ReferralSerializer,
    RestockSubscriptionSerializer,
    SavedCampaignSerializer,
    WalletTxnSerializer,
)


class _CustomerViewSet(viewsets.GenericViewSet):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]


class SavedCampaignViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                           mixins.DestroyModelMixin, _CustomerViewSet):
    serializer_class = SavedCampaignSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return SavedCampaign.objects.none()
        return SavedCampaign.objects.filter(customer=self.request.user).select_related("campaign")

    def perform_create(self, serializer):
        SavedCampaign.objects.get_or_create(  # idempotent save
            customer=self.request.user, campaign=serializer.validated_data["campaign"])


class ProductRequestViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                            _CustomerViewSet):
    serializer_class = ProductRequestSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return ProductRequest.objects.none()
        return ProductRequest.objects.filter(customer=self.request.user)

    def perform_create(self, serializer):
        serializer.save(customer=self.request.user)
        from .requests import on_created
        on_created(serializer.instance)


class RestockSubscriptionViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                                 mixins.DestroyModelMixin, _CustomerViewSet):
    serializer_class = RestockSubscriptionSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return RestockSubscription.objects.none()
        return RestockSubscription.objects.filter(customer=self.request.user)

    def perform_create(self, serializer):
        serializer.save(customer=self.request.user)


@extend_schema_view(
    get=extend_schema(
        tags=["Shop · Engagement"], summary="Customer wallet balance & statement",
        request=None,
        responses={200: WalletResponse}),
)
class WalletView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request):
        lines = (JournalLine.objects
                 .filter(account__code=chart.CUSTOMER_WALLET, customer_id=request.user.id)
                 .select_related("journal_entry").order_by("-posted_at")[:50])
        txns = [{"posted_at": ln.posted_at,
                 "description": ln.journal_entry.description,
                 "debit": ln.debit_amount, "credit": ln.credit_amount} for ln in lines]
        return Response({"balance": str(request.user.wallet_balance),
                         "transactions": WalletTxnSerializer(txns, many=True).data})


@extend_schema_view(
    get=extend_schema(
        tags=["Shop · Engagement"], summary="Customer referral code & credit",
        request=None,
        responses={200: ReferralOverviewResponse}),
)
class ReferralView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    def get(self, request):
        made = Referral.objects.filter(referrer=request.user).select_related("referred")
        earned = sum((r.credit_amount for r in made if r.status == "granted"), 0)
        return Response({"referral_code": request.user.referral_code,
                         "credit_earned": str(earned),
                         "joined_count": sum(1 for r in made if r.status == "granted"),
                         "signed_up_count": len(made),
                         "referrals": ReferralSerializer(made, many=True).data})


class ProductRequestAdminViewSet(mixins.UpdateModelMixin, viewsets.ReadOnlyModelViewSet):
    """Staff: demand signals. PATCH {status, campaign}; POST {id}/merge/ {ids}."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "campaigns"
    queryset = ProductRequest.objects.select_related("customer", "group", "campaign") \
        .order_by("-created_at")
    filterset_fields = ["status", "group", "campaign"]
    search_fields = ["product_text"]

    def get_serializer_class(self):
        from .serializers import ProductRequestAdminSerializer
        return ProductRequestAdminSerializer

    def perform_update(self, serializer):
        before = serializer.instance.campaign_id
        obj = serializer.save()
        if obj.campaign_id and obj.status != "seeded":
            obj.status = "seeded"
        elif not obj.campaign_id and obj.status == "seeded":
            obj.status = "gauging"                 # unlinked: back to weighing demand
        obj.save(update_fields=["status", "updated_at"])
        # status / campaign apply to the whole demand group
        ProductRequest.objects.filter(group=obj).update(status=obj.status, campaign=obj.campaign)
        if obj.campaign_id and obj.campaign_id != before:
            from .requests import notify_requesters
            notify_requesters(obj)

    @extend_schema(tags=["Customers (CRM)"], summary="Demand: one row per request group")
    @action(detail=False, methods=["get"])
    def demand(self, request):
        from .requests import demand_queryset, demand_row
        page = self.paginate_queryset(demand_queryset(request.query_params))
        return self.get_paginated_response([demand_row(h) for h in page])

    @extend_schema(tags=["Customers (CRM)"], summary="Demand tab counts")
    @action(detail=False, methods=["get"], url_path="demand/counts")
    def demand_counts(self, request):
        from .requests import demand_counts
        return Response(demand_counts())

    @extend_schema(tags=["Customers (CRM)"], summary="A demand group with every request in it")
    @action(detail=True, methods=["get"])
    def group(self, request, pk=None):
        from .requests import demand_row, group_members, head
        h = head(self.get_object())
        members = group_members(h)
        pii = has_area_permission(request.user, "orders_customers", "view")
        rows = [{"id": str(m.id), "product_text": m.product_text, "is_head": m.id == h.id,
                 "customer": {"id": str(m.customer_id), "name": m.customer.full_name or "Customer",
                              "phone": m.customer.phone if pii else None,
                              "avatar_url": m.customer.avatar_url or None},
                 "willing_price": str(m.willing_price) if m.willing_price is not None else None,
                 "quantity": m.quantity, "link": m.link or None, "photo_url": m.photo_url or None,
                 "created_at": m.created_at} for m in members]
        return Response({**demand_row(h, members), "requests": rows})

    @extend_schema(tags=["Customers (CRM)"], summary="Other open groups that look like this one")
    @action(detail=True, methods=["get"])
    def similar(self, request, pk=None):
        from .requests import head, similar_heads
        return Response(similar_heads(head(self.get_object())))

    @extend_schema(tags=["Customers (CRM)"], summary="Merge duplicate requests into this one")
    @action(detail=True, methods=["post"])
    def merge(self, request, pk=None):
        from .requests import merge
        ids = (request.data or {}).get("ids") or []
        head = merge(self.get_object(), list(ProductRequest.objects.filter(id__in=ids)))
        from .serializers import ProductRequestAdminSerializer
        return Response(ProductRequestAdminSerializer(head).data)


from django.core.exceptions import ValidationError as DjangoValidationError  # noqa: E402
from rest_framework.exceptions import NotFound, PermissionDenied  # noqa: E402
from rest_framework.permissions import AllowAny  # noqa: E402

from apps.accounts.models import Customer  # noqa: E402
from apps.accounts.permissions import has_area_permission  # noqa: E402

from . import services  # noqa: E402
from .models import CustomerNote, SupportThread  # noqa: E402
from .serializers import (  # noqa: E402
    ConsumePayoutSerializer,
    CustomerNoteSerializer,
    MessageBuyerResponse,
    MessageBuyerSerializer,
    MessageInputSerializer,
    OpenThreadSerializer,
    SupportThreadSerializer,
)


class CustomerSupportViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                             _CustomerViewSet):
    """shop/support/ - the buyer's conversations. Sorted by latest activity;
    ?status=open (open + waiting for you) | resolved."""
    serializer_class = SupportThreadSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return SupportThread.objects.none()
        from django.db.models.functions import Coalesce
        qs = (SupportThread.objects.filter(customer=self.request.user)
              .select_related("order__campaign")
              .annotate(_act=Coalesce("last_activity_at", "created_at"))
              .order_by("-_act"))
        st = self.request.query_params.get("status")
        if st == "open":
            qs = qs.filter(status__in=["open", "pending"])
        elif st == "resolved":
            qs = qs.filter(status="resolved")
        return qs

    def list(self, request, *args, **kwargs):
        from .support import thread_row
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([thread_row(t) for t in page])

    def retrieve(self, request, *args, **kwargs):
        from .support import thread_detail
        return Response(thread_detail(self.get_object()))

    @extend_schema(tags=["Support"], summary="Start a conversation (topic, first message)",
                   request=StartThreadSerializer)
    def create(self, request):
        from apps.orders.models import Order

        from .support import open_thread, thread_detail
        ser = StartThreadSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        order = (get_object_or_404(Order, id=d["order"], customer=request.user)
                 if d.get("order") else None)
        t, existing = open_thread(request.user, topic=d.get("topic") or "other",
                                  body=d.get("body") or d.get("message") or "", order=order,
                                  subject=d.get("subject", ""), attachments=d.get("attachments") or [],
                                  client_id=d.get("client_id", ""))
        return Response({**thread_detail(t), "existing": existing},
                        status=status.HTTP_200_OK if existing else status.HTTP_201_CREATED)

    @extend_schema(tags=["Shop · Support"], summary="Typing indicator: is support typing? (GET) / I'm typing (POST {typing})",
                   request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get", "post"], url_path="typing")
    def typing(self, request, pk=None):
        from .typing import set_typing, typing_state
        thread = self.get_object()                      # only the customer's own threads
        if request.method == "POST":
            set_typing(thread.id, "customer", request.user.full_name, typing=bool(request.data.get("typing", True)))
            return Response(status=204)
        return Response(typing_state(thread.id, "staff"))

    @extend_schema(tags=["Support"], summary="Reply on a support thread",
                   request=MessageInputSerializer)
    @action(detail=True, methods=["post"])
    def reply(self, request, pk=None):
        from .support import add_message, check_rate, clean_attachments, message_payload
        thread = self.get_object()
        from .typing import set_typing
        set_typing(thread.id, "customer", "", typing=False)   # their message replaces "typing..."
        ser = MessageInputSerializer(data=request.data)   # body/files/client_id only (H1)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        check_rate(thread, request.user)
        m = add_message(thread, body=d.get("body", ""), by_customer=request.user,
                        attachments=clean_attachments(d.get("attachments") or [], request.user),
                        client_id=d.get("client_id", ""))
        return Response(message_payload(m), status=status.HTTP_201_CREATED)

    @extend_schema(tags=["Support"], summary="New messages since ?after=<message id>")
    @action(detail=True, methods=["get"])
    def messages(self, request, pk=None):
        from .support import message_payload
        thread = self.get_object()
        qs = thread.messages.select_related("author_staff").order_by("created_at")
        after = request.query_params.get("after")
        if after:
            pivot = thread.messages.filter(id=after).values_list("created_at", flat=True).first()
            if pivot is not None:
                qs = qs.filter(created_at__gt=pivot)
        return Response([message_payload(m) for m in qs])

    @extend_schema(tags=["Support"], summary="Mark support's messages read", request=None)
    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        from django.utils import timezone
        n = self.get_object().messages.filter(author_type="staff", read_at__isnull=True) \
            .update(read_at=timezone.now())
        return Response({"marked": n})

    @extend_schema(tags=["Support"], summary="Unread support messages (badge)")
    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        from .models import SupportMessage
        return Response({"unread": SupportMessage.objects.filter(
            thread__customer=request.user, author_type="staff", read_at__isnull=True).count()})


class StaffSupportViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin,
                          viewsets.GenericViewSet):
    """Ops support inbox (engagement/support/). View: messaging view. Reply,
    assign, resolve, reopen: messaging create (so the Support role can close)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]
    serializer_class = SupportThreadSerializer
    queryset = SupportThread.objects.none()      # router basename; see get_queryset

    def _need(self, action):
        if not has_area_permission(self.request.user, "messaging", action):
            raise PermissionDenied(f"You lack '{action}' on messaging.")

    def get_queryset(self):
        from .support_staff import annotated
        return annotated()

    def list(self, request, *args, **kwargs):
        from .support_staff import inbox, row
        self._need("view")
        page = self.paginate_queryset(inbox(request.query_params, request.user))
        from apps.common.pii import for_viewer
        return self.get_paginated_response(for_viewer(request.user, [row(t) for t in page]))

    def retrieve(self, request, *args, **kwargs):
        from apps.common.pii import for_viewer

        from .support_staff import detail
        self._need("view")
        return Response(for_viewer(request.user, detail(self.get_object().pk)))

    @extend_schema(tags=["Support"], summary="Tab counts for the inbox")
    @action(detail=False, methods=["get"])
    def counts(self, request):
        from .support_staff import counts
        self._need("view")
        return Response(counts(request.user))

    @extend_schema(tags=["Support"], summary="Unread customer messages (badge)")
    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        from .models import SupportMessage
        self._need("view")
        qs = SupportMessage.objects.filter(author_type="customer", read_at__isnull=True) \
            .exclude(thread__status="resolved")
        return Response({"messages": qs.count(),
                         "threads": qs.values("thread").distinct().count()})

    @extend_schema(tags=["Support"], summary="New messages since ?after=<message id>")
    @action(detail=True, methods=["get"])
    def messages(self, request, pk=None):
        from .support_staff import message
        self._need("view")
        t = self.get_object()
        qs = t.messages.select_related("author_staff", "thread__customer").order_by("created_at")
        after = request.query_params.get("after")
        if after:
            pivot = t.messages.filter(id=after).values_list("created_at", flat=True).first()
            if pivot is not None:
                qs = qs.filter(created_at__gt=pivot)
        return Response([message(m) for m in qs])

    @extend_schema(tags=["Support"], summary="Mark the customer's messages read", request=None)
    @action(detail=True, methods=["post"])
    def read(self, request, pk=None):
        from .support_staff import mark_read
        self._need("view")
        return Response({"marked": mark_read(self.get_object(), request.user)})

    @extend_schema(tags=["Support"], summary="Typing indicator: is the customer typing? (GET) / I'm typing (POST {typing})",
                   request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get", "post"], url_path="typing")
    def typing(self, request, pk=None):
        from .typing import set_typing, typing_state
        if request.method == "POST":
            self._need("create")                        # the same as replying
            thread = self.get_object()
            set_typing(thread.id, "staff", request.user.full_name, typing=bool(request.data.get("typing", True)))
            return Response(status=204)
        self._need("view")
        thread = self.get_object()
        return Response(typing_state(thread.id, "customer"))

    @extend_schema(tags=["Support"], summary="Reply (text, event or action card)",
                   request=StaffMessageInputSerializer)
    @action(detail=True, methods=["post"])
    def reply(self, request, pk=None):
        from .support import add_message
        from .support_staff import detail, mark_read
        self._need("create")
        ser = StaffMessageInputSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        t = self.get_object()
        from .typing import set_typing
        set_typing(t.id, "staff", "", typing=False)           # their message replaces "typing..."
        add_message(t, body=d.get("body", ""), by_staff=request.user, kind=d.get("kind") or "text",
                    action=d.get("action") or {}, attachments=d.get("attachments") or [],
                    client_id=d.get("client_id", ""))
        mark_read(t, request.user)                  # replying means you've read it
        return Response(detail(t.pk))

    @extend_schema(tags=["Support"], summary="Assign: {staff_id: uuid | \"me\" | null}")
    @action(detail=True, methods=["post"])
    def assign(self, request, pk=None):
        from apps.accounts.models import StaffUser

        from .support import post_event
        from .support_staff import detail
        self._need("create")
        t = self.get_object()
        sid = (request.data or {}).get("staff_id")
        staff = None
        if sid == "me":
            staff = request.user
        elif sid:
            staff = StaffUser.objects.filter(id=sid, is_active=True).first()
            if staff is None or not has_area_permission(staff, "messaging", "view"):
                return Response({"staff_id": ["Choose an active staff member with support "
                                              "access."]}, status=400)
        t.assigned_to = staff
        t.save(update_fields=["assigned_to", "updated_at"])
        post_event(t, f"Assigned to {staff.full_name.split()[0]}" if staff else "Unassigned")
        from apps.platform.services import record_audit
        record_audit("support_assigned", actor=request.user, target_type="support_thread",
                     target_id=t.id, target_ref=t.subject[:64],
                     metadata={"assigned_to": staff.full_name if staff else None})
        return Response(detail(t.pk))

    @extend_schema(tags=["Support"], summary="Resolve a thread", request=None)
    @action(detail=True, methods=["post"])
    def resolve(self, request, pk=None):
        from .support import post_event
        from .support_staff import detail, mark_read
        self._need("create")
        t = self.get_object()
        post_event(t, "Marked resolved by support.")      # events don't change status
        t.status = "resolved"
        t.save(update_fields=["status", "updated_at"])
        mark_read(t, request.user)
        return Response(detail(t.pk))

    @extend_schema(tags=["Support"], summary="Reopen a resolved thread", request=None)
    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        from .support import post_event
        from .support_staff import detail
        self._need("create")
        t = self.get_object()
        t.status = "open"
        t.save(update_fields=["status", "updated_at"])
        post_event(t, "Reopened by support.")
        return Response(detail(t.pk))


class CustomerNoteViewSet(mixins.ListModelMixin, mixins.CreateModelMixin,
                          viewsets.GenericViewSet):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "orders_customers"
    serializer_class = CustomerNoteSerializer
    queryset = CustomerNote.objects.select_related("author").order_by("-created_at")
    filterset_fields = ["customer"]

    def perform_create(self, serializer):
        serializer.save(author=self.request.user)


@extend_schema_view(
    post=extend_schema(
        tags=["CRM · Customers"], summary="Send a secure payout-update link",
        request=None,
        responses={201: PayoutLinkResponse}),
)
class IssuePayoutLinkView(APIView):
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def post(self, request, customer_id):
        if not has_area_permission(request.user, "orders_customers", "edit"):
            raise PermissionDenied("You lack 'edit' on orders & customers.")
        customer = Customer.objects.filter(id=customer_id).first()
        if not customer:
            raise NotFound("No such customer.")
        link = services.issue_payout_update_link(customer, actor=request.user)
        return Response({"detail": "Secure payout-update link sent.",
                         "expires_at": link.expires_at}, status=status.HTTP_201_CREATED)


@extend_schema_view(
    post=extend_schema(
        tags=["Secure"], summary="Submit a new payout number (token-gated)",
        request=ConsumePayoutSerializer,
        responses={200: DetailResponse}),
)
class ConsumePayoutLinkView(APIView):
    """Public, token-gated: the customer submits a new payout number."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, token):
        ser = ConsumePayoutSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        services.consume_payout_link(token, ser.validated_data["momo_number"])
        return Response({"detail": "Payout number updated."})


class CustomerAdminViewSet(mixins.UpdateModelMixin, viewsets.ReadOnlyModelViewSet):
    """CRM directory: searchable customer list + detail with order counts,
    lifetime value, held funds and wallet balance (orders_customers area)."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "orders_customers"
    search_fields = ["phone", "full_name", "email"]
    ordering_fields = ["created_at", "full_name", "wallet_balance", "order_count",
                       "lifetime_value"]
    filterset_fields = ["is_suspended"]

    def get_serializer_class(self):
        from .serializers import (
            CustomerDetailSerializer,
            CustomerListSerializer,
            CustomerUpdateSerializer,
        )
        if self.action in ("update", "partial_update"):
            return CustomerUpdateSerializer
        return CustomerDetailSerializer if self.action == "retrieve" else CustomerListSerializer

    def update(self, request, *args, **kwargs):
        """Staff edit (email, preferred channel, language, name) - orders_customers edit."""
        from .serializers import CustomerDetailSerializer
        super().update(request, *args, **kwargs)
        obj = self.get_queryset().get(pk=kwargs["pk"])
        return Response(CustomerDetailSerializer(obj, context=self.get_serializer_context()).data)

    @extend_schema(tags=["Customers (CRM)"], summary="Activity feed",
                   description="Orders, payments, refunds, order events, support messages, "
                               "notes, messages sent and payout-number changes, newest first.")
    @action(detail=True, methods=["get"])
    def activity(self, request, pk=None):
        from .activity import customer_activity
        limit = min(200, max(1, int(request.query_params.get("limit", 100) or 100)))
        return Response(customer_activity(self.get_object(), limit=limit))

    def get_queryset(self):
        from decimal import Decimal

        from django.db.models import Count, DecimalField, Q, Sum, Value
        from django.db.models.functions import Coalesce

        from apps.accounts.models import Customer
        from apps.orders.enums import EscrowState
        if getattr(self, "swagger_fake_view", False):
            return Customer.objects.none()
        money = DecimalField(max_digits=16, decimal_places=2)
        paid = [EscrowState.HELD, EscrowState.RELEASED]
        return Customer.objects.annotate(
            order_count=Count("orders", distinct=True),
            lifetime_value=Coalesce(
                Sum("orders__total_amount", filter=Q(orders__escrow_state__in=paid)),
                Value(Decimal("0")), output_field=money),
            held_funds=Coalesce(
                Sum("orders__total_amount", filter=Q(orders__escrow_state=EscrowState.HELD)),
                Value(Decimal("0")), output_field=money),
        ).order_by("-created_at")

    @extend_schema(tags=["Customers (CRM)"], summary="Suspend a customer",
                   request=None, responses={200: DetailResponse})
    @action(detail=True, methods=["post"])
    def suspend(self, request, pk=None):
        self._require_edit()
        c = self.get_object()
        c.is_suspended = True
        c.save(update_fields=["is_suspended", "updated_at"])
        c.sessions.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        return Response({"detail": "Customer suspended."})

    @extend_schema(tags=["Customers (CRM)"], summary="Un-suspend a customer",
                   request=None, responses={200: DetailResponse})
    @action(detail=True, methods=["post"])
    def unsuspend(self, request, pk=None):
        self._require_edit()
        c = self.get_object()
        c.is_suspended = False
        c.save(update_fields=["is_suspended", "updated_at"])
        return Response({"detail": "Customer un-suspended."})

    @extend_schema(tags=["Customers (CRM)"], summary="Message a buyer",
                   description="Queues a one-off message on the chosen channel. It is "
                               "logged in notifications/log and, with order_id, on the "
                               "order timeline. Needs orders_customers edit or "
                               "messaging create.",
                   request=MessageBuyerSerializer, responses={201: MessageBuyerResponse})
    @action(detail=True, methods=["post"], permission_classes=[IsStaff])
    def message(self, request, pk=None):
        from django.shortcuts import get_object_or_404
        from rest_framework.exceptions import ValidationError

        from apps.notifications import api as notif
        from apps.notifications.engine import _to_address
        from apps.notifications.models import NotificationChannelConfig
        from apps.orders.models import Order, OrderEvent
        if not (has_area_permission(request.user, "orders_customers", "edit")
                or has_area_permission(request.user, "messaging", "create")):
            raise PermissionDenied("Messaging a buyer needs orders_customers:edit or "
                                   "messaging:create.")
        ser = MessageBuyerSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        customer = self.get_object()
        order = (get_object_or_404(Order, id=d["order_id"], customer=customer)
                 if d.get("order_id") else None)
        channel = d["channel"]
        if not NotificationChannelConfig.objects.filter(channel=channel,
                                                        is_active=True).exists():
            raise ValidationError({"channel": f"The {channel} channel is switched off."})
        if not _to_address(customer, channel):
            raise ValidationError({"channel": f"This customer has no {channel} address."})
        import uuid
        n, _ = notif.queue_direct(
            customer, channel, d["body"], subject=d.get("subject", ""),
            dedupe_key=f"msg:{uuid.uuid4().hex}",
            related_order_id=order.id if order else None)
        if order:
            OrderEvent.objects.create(
                order=order, type="message_sent", actor=request.user,
                description=f"{channel.title()} message: {d['body'][:500]}")
        return Response({"status": "queued", "notification_id": str(n.id)},
                        status=status.HTTP_201_CREATED)

    def _require_edit(self):
        from apps.accounts.permissions import has_area_permission
        if not has_area_permission(self.request.user, "orders_customers", "edit"):
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("You lack 'edit' on orders & customers.")

    def _need_edit(self):
        from apps.accounts.permissions import has_area_permission
        if not has_area_permission(self.request.user, "orders_customers", "edit"):
            raise PermissionDenied("You lack 'edit' on orders customers.")

    @extend_schema(tags=["Customers (admin)"], summary="Unlock an account locked with 'Not you?'",
                   request=None, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"])
    def unlock(self, request, pk=None):
        """After checking with the customer: unfreeze payouts and wallet spending. Audited."""
        self._need_edit()
        c = self.get_object()
        c.payouts_frozen = False
        c.save(update_fields=["payouts_frozen", "updated_at"])
        from apps.platform.services import record_audit
        record_audit("customer_unlocked", actor=request.user, target_type="customer", target_id=c.id,
                     target_ref=c.phone, metadata={})
        return Response({"payouts_frozen": False})

    @extend_schema(tags=["Customers (admin)"], summary="Approve a payout number flagged for review",
                   request=None, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"], url_path="approve-payout")
    def approve_payout(self, request, pk=None):
        """The wallet name didn't match: Ops checked with the customer. The 48h hold still applies."""
        self._need_edit()
        c = self.get_object()
        c.payout_needs_review = False
        c.save(update_fields=["payout_needs_review", "updated_at"])
        from apps.platform.services import record_audit
        record_audit("payout_number_approved", actor=request.user, target_type="customer", target_id=c.id,
                     target_ref=c.phone, metadata={})
        return Response({"payout_needs_review": False})


class CustomerAddressViewSet(viewsets.ModelViewSet):
    """Staff: a customer's saved addresses (?customer=<id>). orders_customers area."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff, RoleAreaPermission]
    required_area = "orders_customers"
    filterset_fields = ["customer"]
    pagination_class = None

    def get_serializer_class(self):
        from .serializers import CustomerAddressSerializer
        return CustomerAddressSerializer

    def get_queryset(self):
        from .models import CustomerAddress
        return CustomerAddress.objects.all()


class ShopAddressViewSet(viewsets.ModelViewSet):
    """Customer: my saved addresses. delivery_fee is set by staff."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    pagination_class = None

    def get_serializer_class(self):
        from .serializers import ShopAddressSerializer
        return ShopAddressSerializer

    def get_queryset(self):
        from .models import CustomerAddress
        if getattr(self, "swagger_fake_view", False):   # API docs: no signed-in buyer to filter by
            return CustomerAddress.objects.none()
        return CustomerAddress.objects.filter(customer=self.request.user)

    def perform_create(self, serializer):
        first = not self.get_queryset().exists()
        serializer.save(customer=self.request.user,
                        is_default=serializer.validated_data.get("is_default") or first)



class FunnelEventsView(APIView):
    """POST shop/events/ - storefront funnel tracking for the conversion report.
    Body: one event object or {"events": [...]}; each {event, campaign_id,
    device_id?, channel?, device?}. Signed-in buyers are keyed by customer id,
    anonymous visitors by device_id (required then). Unknown campaigns are
    skipped. Returns 202 {accepted}."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [AllowAny]
    throttle_scope = "events"

    def get_throttles(self):
        from apps.common.throttles import ScopedRateThrottle
        return [ScopedRateThrottle()]

    @extend_schema(tags=["Shop · Tracking"], summary="Record storefront funnel events", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        from rest_framework.exceptions import ValidationError

        from apps.campaigns.models import Campaign

        from .models import FunnelEvent
        data = request.data if isinstance(request.data, dict) else {}
        rows = data.get("events") if "events" in data else [data]
        if not isinstance(rows, list) or not rows or len(rows) > 50:
            raise ValidationError({"events": ["Send 1–50 events."]})
        kinds = {k for k, _ in FunnelEvent.EVENTS}
        customer = request.user if isinstance(request.user, Customer) else None
        ids = {str(r.get("campaign_id")) for r in rows if isinstance(r, dict)}
        valid = {str(i) for i in Campaign.objects.filter(
            id__in=[i for i in ids if _is_uuid(i)]).values_list("id", flat=True)}
        out = []
        for r in rows:
            if not isinstance(r, dict) or r.get("event") not in kinds:
                raise ValidationError({"event": [f"Use one of: {', '.join(sorted(kinds))}."]})
            key = str(customer.id) if customer else str(r.get("device_id") or "")[:64]
            if not key:
                raise ValidationError({"device_id": ["Required when not signed in."]})
            if str(r.get("campaign_id")) not in valid:
                continue
            channel = r.get("channel") if r.get("channel") in (
                "whatsapp", "sms", "organic", "referral") else ""
            device = r.get("device") if r.get("device") in ("android", "ios", "web") else ""
            out.append(FunnelEvent(event=r["event"], campaign_id=r["campaign_id"],
                                   visitor_key=key, customer=customer, channel=channel,
                                   device=device))
        FunnelEvent.objects.bulk_create(out)
        return Response({"accepted": len(out)}, status=202)


def _is_uuid(v):
    import uuid
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False



class RefundPolicyView(APIView):
    """GET shop/refund-policy/ - the published translation for the buyer's
    language (signed-in: their app language; else ?language=), else English.
    English stays the legal version."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(tags=["Shop · Account"], summary="Refund policy text", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from apps.platform.services import get_settings
        refund = get_settings("refund")
        lang = (request.user.language if isinstance(request.user, Customer)
                else request.query_params.get("language", "en"))
        tr = (refund.get("policy_text_i18n") or {}).get(lang) or {}
        # "Last updated" on the page: when the refund settings were last saved.
        from apps.platform.models import Setting
        saved = Setting.objects.filter(group="refund").values_list("updated_at", flat=True).first()
        updated_at = saved.isoformat() if saved else None
        if lang != "en" and tr.get("status") == "published" and tr.get("text"):
            return Response({"language": lang, "text": tr["text"], "is_translation": True,
                             "legal_text": refund.get("policy_text", ""), "updated_at": updated_at})
        return Response({"language": "en", "text": refund.get("policy_text", ""),
                         "is_translation": False, "updated_at": updated_at})



class ShopStatsView(APIView):
    """GET shop/stats/ - hero figures (public, cached 10 minutes).
    saved_by_buyers_ghs = Σ over paid, non-refunded orders of
    max(0, local_retail_ref − unit_price_locked) × quantity, for products with a
    local_retail_ref. target_hit_rate = reached ÷ (reached + failed) over 12
    months; staff-cancelled campaigns excluded."""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Shop · Browse"], summary="Public hero stats", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from django.core.cache import cache
        data = cache.get("shop_stats_v1")
        if data is None:
            data = _shop_stats()
            cache.set("shop_stats_v1", data, 600)
        return Response(data)


def _shop_stats():
    from datetime import timedelta
    from decimal import Decimal

    from django.utils import timezone

    from apps.campaigns.models import Campaign
    from apps.orders.models import Order
    now = timezone.now()
    live = Campaign.objects.filter(status__in=["live", "closing"]).count()
    closed = Campaign.objects.filter(closed_at__gte=now - timedelta(days=365))
    reached = closed.filter(status="target_met").count()
    failed = closed.filter(status="failed").count()
    saved = Decimal("0")
    for o in (Order.objects.filter(escrow_state__in=["held", "released"])
              .exclude(status="cancelled")
              .filter(campaign__product__local_retail_ref__isnull=False)
              .values("quantity", "unit_price_locked", "campaign__product__local_retail_ref")):
        gap = o["campaign__product__local_retail_ref"] - o["unit_price_locked"]
        if gap > 0:
            saved += gap * o["quantity"]
    return {"live_campaigns": live,
            "target_hit_rate": round(reached / (reached + failed), 4) if (reached + failed) else None,
            "saved_by_buyers_ghs": f"{saved:.2f}", "as_of": now.isoformat()}


def _sms_countries():
    from apps.accounts.customer_security import _otp_settings
    return _otp_settings()["countries"] or ["GH"]


def _email_code_countries():
    from apps.accounts.customer_security import _otp_settings
    return _otp_settings()["email_countries"]


class ShopConfigView(APIView):
    """GET shop/config/ - public settings the storefront needs (cached 10 min)."""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Shop · Browse"], summary="Public storefront config", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from django.conf import settings as dj
        from django.core.cache import cache

        from apps.accounts import customer_security as cs
        from apps.platform.services import get_settings
        data = cache.get("shop_config_v1")
        if data is None:
            company, refund = get_settings("company"), get_settings("refund")
            days = [int(x) for x in str(company.get("support_days", "")).split(",")
                    if x.strip().isdigit()]
            data = {"support": {"whatsapp": company.get("support_whatsapp") or None,
                                "phone": company.get("support_phone") or None,
                                "email": company.get("support_email") or None,
                                "hours": {"days": days,
                                          "open": company.get("support_open", "08:00"),
                                          "close": company.get("support_close", "19:00"),
                                          "tz": "Africa/Accra",
                                          "label": company.get("support_hours") or None},
                                "reply_within_minutes": company.get("support_reply_minutes", 120)},
                    "damage_report_hours": refund.get("damage_window_hours", 48),
                    "refund_sla_working_days": refund.get("sla_working_days"),
                    "company": {"name": company.get("name") or "Ekatostore",
                                "address": company.get("address") or None},
                    "terms_version": company.get("terms_version"),
                    "terms_url": company.get("terms_url") or None,
                    # Countries whose numbers can receive sign-in codes (Ops -> Notifications):
                    # the phone field's country picker shows exactly these.
                    "sms_countries": _sms_countries(),
                    # ...and those whose codes go by email (sign-up then asks for an email).
                    "email_code_countries": _email_code_countries(),
                    "otp_ttl_seconds": cs.EXPIRES_IN, "password_policy": cs.POLICY,
                    "features": {"google": bool(getattr(dj, "GOOGLE_OAUTH_CLIENT_IDS", [])),
                                 "email_code": True, "voice_code": False,
                                 "challenge": _turnstile_on()},
                    "turnstile_site_key": _turnstile_site_key(),
                    "google_client_id": (list(getattr(dj, "GOOGLE_OAUTH_CLIENT_IDS", []))
                                         or [None])[0],
                    "languages": [{"code": "en", "name": "English"},
                                  {"code": "tw", "name": "Twi"}],
                    "cancel_refund_days": {"min": 3, "max": int(refund.get("sla_working_days", 5))},
                    "referral_credit_ghs": str(getattr(dj, "REFERRAL_CREDIT_AMOUNT", 30))}
            cache.set("shop_config_v1", data, 600)
        return Response(data)


class ShopMeSummaryView(APIView):
    """GET shop/me/summary/ - the buyer's open commitments and money in flight."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]

    @extend_schema(tags=["Shop · Account"], summary="My orders & money summary", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from django.db.models import Sum

        from apps.finance.models import Refund
        from apps.orders.models import Order
        mine = Order.objects.filter(customer=request.user)
        open_ = mine.exclude(status__in=["delivered", "cancelled"]).exclude(escrow_state="pending")
        held = mine.filter(escrow_state="held").aggregate(s=Sum("total_amount"))["s"] or 0
        pending = (Refund.objects.filter(order__customer=request.user,
                                         status__in=["queued", "processing", "failed"])
                   .aggregate(s=Sum("amount"))["s"] or 0)
        from apps.engagement.models import SavedCampaign
        from apps.orders.buyer import counts
        c = counts(request.user)
        saved_vs_retail = sum(
            max(0, (o.campaign.product.local_retail_ref - o.unit_price_locked)) * o.quantity
            for o in mine.filter(escrow_state__in=["held", "released"])
            .exclude(status="cancelled").select_related("campaign__product")
            if o.campaign.product.local_retail_ref is not None)
        return Response({"open_commitments": open_.count(), "funds_held_ghs": f"{held:.2f}",
                         "refund_pending_ghs": f"{pending:.2f}", "open_orders": c["open"],
                         "in_transit": c["in_transit"], "completed": c["completed"],
                         "refunds_pending": Refund.objects.filter(
                             order__customer=request.user,
                             status__in=["queued", "processing", "failed"]).count(),
                         "saved_count": SavedCampaign.objects.filter(customer=request.user).count(),
                         "saved_vs_retail_ghs": f"{saved_vs_retail:.2f}"})



class ShopUploadSignView(APIView):
    """POST shop/uploads/sign/ - buyers sign a photo upload (product requests).
    Folder ekatostore/requests/<customer>; images only; `uploads` throttle."""
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsCustomer]
    throttle_scope = "uploads"

    def get_throttles(self):
        from apps.common.throttles import ScopedRateThrottle
        return [ScopedRateThrottle()]

    @extend_schema(tags=["Shop · Account"], summary="Sign a photo upload", responses=OpenApiTypes.OBJECT, request=OpenApiTypes.OBJECT)
    def post(self, request):
        from django.conf import settings

        from apps.common.cloudinary import CloudinaryNotConfigured, build_upload_signature
        purpose = (request.data or {}).get("purpose", "requests")
        if purpose not in ("requests", "support", "avatars", "reviews"):
            return Response({"purpose": ["Use requests, support, avatars or reviews."]}, status=400)
        folder = f"{settings.CLOUDINARY_UPLOAD_FOLDER}/{purpose}/{request.user.id}"
        if purpose == "avatars":
            from apps.accounts.avatars import folder_for
            folder = folder_for("customers", request.user.id)
        formats = "jpg,jpeg,png,webp,heic" + (",pdf" if purpose == "support" else "")
        try:
            extra = {"allowed_formats": formats}
            if purpose != "support":   # support may be a PDF; requests, reviews, avatars are images
                # Re-encoded on arrival, so the stored photo has no hidden data (EXIF GPS location).
                extra["transformation"] = "c_limit,w_2400,h_2400"
            data = build_upload_signature(folder, extra=extra)
        except CloudinaryNotConfigured:
            return Response({"code": "storage_unconfigured",
                             "detail": "Image storage is not configured."}, status=503)
        limit = 10 if purpose == "support" else 5
        accept = ["image/jpeg", "image/png", "image/webp", "image/heic"] + (
            ["application/pdf"] if purpose == "support" else [])
        return Response({**data, "max_bytes": limit * 1024 * 1024, "accept": accept,
                         "max_files": 5})



GH_REGIONS = {
    "Greater Accra": ["Accra", "Tema", "Madina", "Adenta", "Spintex", "East Legon", "Dansoman",
                      "Kasoa", "Ashaley Botwe", "Teshie", "Nungua", "Lapaz", "Achimota"],
    "Ashanti": ["Kumasi", "Obuasi", "Ejisu", "Konongo", "Mampong"],
    "Western": ["Takoradi", "Sekondi", "Tarkwa"], "Western North": ["Sefwi Wiawso", "Bibiani"],
    "Central": ["Cape Coast", "Winneba", "Kasoa", "Mankessim"],
    "Eastern": ["Koforidua", "Nkawkaw", "Nsawam", "Akosombo"],
    "Volta": ["Ho", "Hohoe", "Keta", "Aflao"], "Oti": ["Dambai", "Jasikan"],
    "Northern": ["Tamale", "Yendi"], "Savannah": ["Damongo", "Bole"],
    "North East": ["Nalerigu", "Walewale"], "Upper East": ["Bolgatanga", "Navrongo", "Bawku"],
    "Upper West": ["Wa", "Tumu"], "Bono": ["Sunyani", "Berekum"],
    "Bono East": ["Techiman", "Kintampo"], "Ahafo": ["Goaso", "Bechem"],
}
TYPICAL_DAYS = {"Greater Accra": (1, 2)}


class RegionsView(APIView):
    """GET shop/regions/ - Ghana's 16 regions with common towns (free text still OK)."""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Shop · Account"], summary="Regions and towns", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        return Response([{"region": r, "towns": t} for r, t in GH_REGIONS.items()])


class DeliveryFeePreviewView(APIView):
    """GET shop/delivery-fee/?region=&town= -> {fee, typical_days}"""
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(tags=["Shop · Account"], summary="Delivery fee for a region", responses=OpenApiTypes.OBJECT)
    def get(self, request):
        from decimal import Decimal

        from apps.orders.pricing import delivery_fee
        region = request.query_params.get("region", "")
        if not region:
            return Response({"region": ["Choose a region."]}, status=400)
        campaign = None
        if request.query_params.get("campaign"):
            from apps.campaigns.models import Campaign
            campaign = Campaign.objects.select_related("product", "category").filter(
                id=request.query_params["campaign"]).first()
        town = request.query_params.get("town", "")
        fee = delivery_fee(subtotal=Decimal("0"), region=region, ship_to={"region": region, "city": town},
                           campaign=campaign)
        lo, hi = TYPICAL_DAYS.get(region, (2, 5))
        return Response({"fee": str(fee), "typical_days": {"min": lo, "max": hi},
                         "note": "Days after the shipment reaches our warehouse."})



def _turnstile_on():
    from apps.accounts import turnstile
    return turnstile.enabled()


def _turnstile_site_key():
    from apps.accounts import turnstile
    return turnstile.site_key()


class StaffReviewViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """Ops: verified product reviews - read them, hide abusive ones, publish again.
    Area: campaigns (view to read, edit to hide/publish). Every change is audited."""
    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    def _need(self, action):
        if not has_area_permission(self.request.user, "campaigns", action):
            raise PermissionDenied(f"You lack '{action}' on campaigns.")

    def get_queryset(self):
        from .models import ProductReview
        qs = ProductReview.objects.select_related("customer", "product", "campaign").order_by("-created_at")
        p = self.request.query_params
        if p.get("status") in ("published", "hidden"):
            qs = qs.filter(status=p["status"])
        if p.get("rating", "").isdigit():
            qs = qs.filter(rating=int(p["rating"]))
        if p.get("product"):
            qs = qs.filter(product_id=p["product"])
        return qs

    def _row(self, r):
        from .reviews import public_review
        return {**public_review(r), "status": r.status, "hidden_reason": r.hidden_reason,
                "product": {"id": str(r.product_id), "title": r.product.title},
                "order_id": str(r.order_id), "customer_id": str(r.customer_id)}

    @extend_schema(tags=["Reviews"], summary="Product reviews (filter: status, rating, product)", responses=OpenApiTypes.OBJECT)
    def list(self, request, *args, **kwargs):
        self._need("view")
        page = self.paginate_queryset(self.get_queryset())
        rows = [self._row(r) for r in (page if page is not None else self.get_queryset())]
        return self.get_paginated_response(rows) if page is not None else Response(rows)

    def _get(self, pk):
        from .models import ProductReview
        try:
            return ProductReview.objects.select_related("customer", "product", "campaign").get(pk=pk)
        except (ProductReview.DoesNotExist, ValueError, DjangoValidationError):
            raise NotFound("No such review.") from None

    @extend_schema(tags=["Reviews"], summary="Hide a review (reason optional)", request=OpenApiTypes.OBJECT,
                   responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"])
    def hide(self, request, pk=None):
        from .reviews import set_visibility
        self._need("edit")
        r = set_visibility(self._get(pk), published=False, actor=request.user, reason=str((request.data or {}).get("reason", "")))
        return Response(self._row(r))

    @extend_schema(tags=["Reviews"], summary="Publish a hidden review again", request=None, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        from .reviews import set_visibility
        self._need("edit")
        return Response(self._row(set_visibility(self._get(pk), published=True, actor=request.user)))
