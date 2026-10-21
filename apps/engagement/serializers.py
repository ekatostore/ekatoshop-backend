from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field, extend_schema_serializer
from rest_framework import serializers

from apps.common.pii import PiiMaskMixin

from apps.common.drf_fields import LenientDecimalField
from apps.notifications.enums import Channel as CommsChannel   # labelled: matches CommsChannelEnum in the API docs
from .models import ProductRequest, Referral, RestockSubscription, SavedCampaign


class SavedCampaignSerializer(serializers.ModelSerializer):
    campaign_title = serializers.CharField(source="campaign.title", read_only=True)

    class Meta:
        model = SavedCampaign
        fields = ["id", "campaign", "campaign_title", "campaign_card", "created_at"]
        read_only_fields = ["id", "created_at"]

    campaign_card = serializers.SerializerMethodField()

    def get_campaign_card(self, obj) -> dict | None:
        from apps.orders.pricing import band_tier
        c = obj.get("campaign") if isinstance(obj, dict) else obj.campaign
        if c is None:
            return None
        t = band_tier(c)
        img = next(iter(c.images.all()), None)
        return {"id": str(c.id), "code": c.code, "status": c.status,
                "unit_price_ghs": str(t.unit_price_ghs) if t else None,
                "committed_units": c.committed_units, "moq_target": c.moq_target,
                "deadline": c.deadline, "closed_at": c.closed_at,
                "image_url": img.url if img else None}


PUBLIC_REQUEST_STATUS = {"open": "sourcing", "gauging": "sourcing",
                         "no_supplier": "no_supplier", "seeded": "open", "closed": "closed"}


@extend_schema_serializer(component_name="ProductRequestEntry")
class ProductRequestSerializer(serializers.ModelSerializer):
    def validate_photo_url(self, value):
        """Only a photo the buyer uploaded (our Cloudinary, their requests folder) - like reviews."""
        if not value:
            return value
        from urllib.parse import urlparse

        from django.conf import settings
        request = self.context.get("request")
        cid = getattr(getattr(request, "user", None), "id", None)
        u = urlparse(value)
        folder = f"/{settings.CLOUDINARY_UPLOAD_FOLDER}/requests/{cid}/"
        if (u.scheme != "https" or u.netloc != "res.cloudinary.com"
                or not u.path.startswith(f"/{settings.CLOUDINARY_CLOUD_NAME}/image/") or folder not in u.path):
            raise serializers.ValidationError("Upload the photo here rather than linking to one.")
        return value

    """Buyer view. `status` is the word buyers see: sourcing · no_supplier ·
    open (a campaign is live for it) · closed."""
    status = serializers.SerializerMethodField()
    people_asking = serializers.SerializerMethodField()
    campaign = serializers.SerializerMethodField()

    class Meta:
        model = ProductRequest
        fields = ["id", "product_text", "link", "photo_url", "willing_price", "quantity",
                  "status", "people_asking", "campaign", "expires_at", "created_at"]
        read_only_fields = ["id", "status", "expires_at", "created_at"]

    def get_status(self, obj) -> str:
        return PUBLIC_REQUEST_STATUS.get(obj.status, "sourcing")

    def get_people_asking(self, obj) -> int:
        from .requests import people_asking
        return people_asking(obj)

    def get_campaign(self, obj) -> dict | None:
        head = obj.group or obj
        c = obj.campaign or head.campaign
        if not c:
            return None
        from apps.orders.pricing import band_tier
        t = band_tier(c)
        return {"id": str(c.id), "code": c.code,
                "unit_price_ghs": str(t.unit_price_ghs) if t else None,
                "opened_at": c.published_at}


class ProductRequestAdminSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.full_name", read_only=True)
    people_asking = serializers.SerializerMethodField()

    class Meta:
        model = ProductRequest
        fields = ["id", "customer", "customer_name", "product_text", "link", "photo_url",
                  "willing_price", "quantity", "status", "group", "campaign", "people_asking",
                  "expires_at", "created_at"]
        read_only_fields = ["id", "customer", "customer_name", "product_text", "link",
                            "photo_url", "willing_price", "quantity", "group", "people_asking",
                            "expires_at", "created_at"]

    def get_people_asking(self, obj) -> int:
        from .requests import people_asking
        return people_asking(obj)


class RestockSubscriptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RestockSubscription
        fields = ["id", "campaign", "product", "channel", "created_at"]
        read_only_fields = ["id", "created_at"]


class ReferralSerializer(serializers.ModelSerializer):
    referred_name = serializers.CharField(source="referred.full_name", read_only=True)

    class Meta:
        model = Referral
        fields = ["id", "referred", "referred_name", "credit_amount", "status",
                  "granted_at", "created_at"]


class WalletTxnSerializer(serializers.Serializer):
    posted_at = serializers.DateTimeField()
    description = serializers.CharField()
    debit = LenientDecimalField(max_digits=14, decimal_places=2)
    credit = LenientDecimalField(max_digits=14, decimal_places=2)


from .models import CustomerNote, SupportMessage, SupportThread  # noqa: E402


class SupportMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = SupportMessage
        fields = ["id", "kind", "author_type", "author_staff", "body", "action", "attachments",
                  "client_id", "read_at", "created_at"]
        read_only_fields = fields


class SupportThreadSerializer(serializers.ModelSerializer):
    messages = SupportMessageSerializer(many=True, read_only=True)

    class Meta:
        model = SupportThread
        fields = ["id", "subject", "status", "topic", "order", "refund", "last_activity_at",
                  "messages", "created_at"]
        read_only_fields = ["id", "status", "created_at"]


class OpenThreadSerializer(serializers.Serializer):
    subject = serializers.CharField(max_length=160)
    message = serializers.CharField(required=False, allow_blank=True, default="")
    order = serializers.UUIDField(required=False, allow_null=True)


class MessageInputSerializer(serializers.Serializer):
    body = serializers.CharField(max_length=4000, required=False, allow_blank=True)
    attachments = serializers.ListField(child=serializers.DictField(), required=False)
    client_id = serializers.CharField(max_length=64, required=False, allow_blank=True)


class StaffMessageInputSerializer(MessageInputSerializer):
    kind = serializers.ChoiceField(choices=["text", "event", "action"], required=False)
    action = serializers.DictField(required=False,
                                   help_text='e.g. {"type": "update_refund_destination", '
                                             '"refund_id", "title", "body", "cta"}')


class StartThreadSerializer(serializers.Serializer):
    topic = serializers.ChoiceField(choices=["delivery", "refund", "address", "damaged",
                                             "payment", "other", "scam"], required=False)
    body = serializers.CharField(max_length=4000, required=False, allow_blank=True)
    message = serializers.CharField(max_length=4000, required=False, allow_blank=True, help_text="Legacy alias for body.")
    subject = serializers.CharField(max_length=160, required=False, allow_blank=True)
    order = serializers.UUIDField(required=False, allow_null=True)
    attachments = serializers.ListField(child=serializers.DictField(), required=False)
    client_id = serializers.CharField(max_length=64, required=False, allow_blank=True)


class CustomerNoteSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source="author.full_name", read_only=True,
                                        allow_null=True, default=None)

    class Meta:
        model = CustomerNote
        fields = ["id", "customer", "author", "author_name", "body", "created_at"]
        read_only_fields = ["id", "author", "created_at"]


class ConsumePayoutSerializer(serializers.Serializer):
    momo_number = serializers.CharField(max_length=20)


class CustomerListSerializer(PiiMaskMixin, serializers.ModelSerializer):
    order_count = serializers.IntegerField(read_only=True)
    lifetime_value = LenientDecimalField(max_digits=16, decimal_places=2, read_only=True)
    held_funds = LenientDecimalField(max_digits=16, decimal_places=2, read_only=True)

    class Meta:
        from apps.accounts.models import Customer
        model = Customer
        fields = ["id", "full_name", "phone", "email", "avatar_url", "wallet_balance",
                  "created_at", "is_suspended", "order_count", "lifetime_value", "held_funds"]


class CustomerAddressSerializer(PiiMaskMixin, serializers.ModelSerializer):
    class Meta:
        from .models import CustomerAddress
        model = CustomerAddress
        fields = ["id", "customer", "label", "recipient_name", "line1", "line2", "area", "city",
                  "region", "contact_phone", "notes", "delivery_fee", "is_default",
                  "open_orders_count", "created_at"]
        read_only_fields = ["id", "created_at", "open_orders_count"]

    open_orders_count = serializers.SerializerMethodField()

    def get_open_orders_count(self, obj) -> int:
        from apps.orders.models import Order
        return (Order.objects.filter(customer_id=obj.customer_id,
                                     ship_to_snapshot__address_id=str(obj.id))
                .exclude(status__in=["delivered", "cancelled"]).count())

    def save(self, **kwargs):
        obj = super().save(**kwargs)
        if obj.is_default:
            type(obj).objects.filter(customer_id=obj.customer_id).exclude(id=obj.id) \
                .update(is_default=False)
        return obj


class ShopAddressSerializer(CustomerAddressSerializer):
    class Meta(CustomerAddressSerializer.Meta):
        read_only_fields = ["id", "customer", "delivery_fee", "created_at"]


class CustomerUpdateSerializer(serializers.ModelSerializer):
    """What staff may edit on a customer (Contact card)."""
    class Meta:
        from apps.accounts.models import Customer
        model = Customer
        fields = ["full_name", "email", "preferred_channel", "language"]

    def validate_email(self, value):
        from apps.accounts.models import Customer
        if value and Customer.objects.filter(email__iexact=value).exclude(
                id=self.instance.id).exists():
            raise serializers.ValidationError("Another customer uses this email.")
        return value


class CustomerDetailSerializer(CustomerListSerializer):
    orders_by_status = serializers.SerializerMethodField()
    addresses = serializers.SerializerMethodField()
    pay_method = serializers.SerializerMethodField()
    payout = serializers.SerializerMethodField()
    referred_count = serializers.SerializerMethodField()
    refunded_total = serializers.SerializerMethodField()
    cancelled_by_buyer = serializers.SerializerMethodField()

    class Meta(CustomerListSerializer.Meta):
        fields = CustomerListSerializer.Meta.fields + [
            "referral_code", "preferred_channel", "language", "phone_verified",
            "orders_by_status", "addresses", "pay_method", "payout", "referred_count",
            "refunded_total", "cancelled_by_buyer",
            # Customer protections (Ops: Unlock account / Approve payout number)
            "payouts_frozen", "payout_needs_review", "payout_hold_until"]

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_addresses(self, customer):
        """Saved addresses; if none are saved yet, distinct ship-to snapshots from
        orders (id null, source 'order')."""
        saved = CustomerAddressSerializer(customer.addresses.all(), many=True).data
        if saved:
            return [{**a, "source": "saved"} for a in saved]
        seen, out = set(), []
        from apps.orders.models import Order
        for snap in (Order.objects.filter(customer=customer).exclude(ship_to_snapshot={})
                     .order_by("-created_at").values_list("ship_to_snapshot", "delivery_fee")[:20]):
            data, fee = snap
            key = (data.get("line1") or data.get("area") or "", data.get("city") or "")
            if key in seen or not any(key):
                continue
            seen.add(key)
            out.append({"id": None, "source": "order", "label": data.get("label", ""),
                        "line1": data.get("line1") or data.get("area") or "",
                        "line2": data.get("line2", ""), "area": data.get("area", ""),
                        "city": data.get("city", ""), "region": data.get("region", ""),
                        "contact_phone": data.get("phone", ""),
                        "delivery_fee": str(fee) if fee is not None else None,
                        "is_default": not out})
        return out

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_pay_method(self, customer):
        from apps.orders.models import Payment
        p = (Payment.objects.filter(order__customer=customer, status="succeeded")
             .exclude(channel="wallet").order_by("-paid_at").first())
        if not p:
            return None
        number = f"•••• {p.card_last4}" if p.card_last4 else None
        return {"provider": p.provider or p.get_channel_display(), "number": number,
                "channel": p.channel, "last_used_at": p.paid_at}

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_payout(self, customer):
        from apps.common.text import mask_phone, momo_provider
        number = customer.momo_payout_number or customer.phone
        return {"provider": momo_provider(number)[1], "number": mask_phone(number),
                "is_login_phone": not customer.momo_payout_number
                or customer.momo_payout_number == customer.phone}

    @extend_schema_field(OpenApiTypes.INT)
    def get_referred_count(self, customer):
        from .models import Referral
        return Referral.objects.filter(referrer=customer).count()

    @extend_schema_field(OpenApiTypes.DECIMAL)
    def get_refunded_total(self, customer):
        from django.db.models import Sum

        from apps.finance.models import Refund
        v = Refund.objects.filter(order__customer=customer, status="completed") \
            .aggregate(s=Sum("amount"))["s"]
        return f"{(v or 0):.2f}"

    @extend_schema_field(OpenApiTypes.INT)
    def get_cancelled_by_buyer(self, customer):
        from apps.orders.models import Order
        return (Order.objects.filter(customer=customer, status="cancelled")
                .exclude(cancel_reason="campaign_failed")
                .exclude(events__type="cancelled_by_staff").distinct().count())

    @extend_schema_field(OpenApiTypes.OBJECT)
    def get_orders_by_status(self, customer):
        from django.db.models import Count

        from apps.orders.models import Order
        return dict(Order.objects.filter(customer=customer)
                    .values_list("status").annotate(n=Count("id")))


class MessageBuyerSerializer(serializers.Serializer):
    channel = serializers.ChoiceField(choices=CommsChannel.choices)
    body = serializers.CharField(max_length=2000)
    subject = serializers.CharField(required=False, allow_blank=True, default="",
                                    max_length=160, help_text="Email only.")
    order_id = serializers.UUIDField(required=False, allow_null=True, default=None)


class MessageBuyerResponse(serializers.Serializer):
    status = serializers.CharField()
    notification_id = serializers.UUIDField()
