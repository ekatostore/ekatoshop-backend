"""
Engagement & CRM (Phase 8a): referrals (wallet earn), saved campaigns, product
requests (demand signals), restock subscriptions.
"""
from django.db import models
from django.utils import timezone

from apps.common.models import TimeStampedUUIDModel

from . import enums


class Referral(TimeStampedUUIDModel):
    referrer = models.ForeignKey("accounts.Customer", on_delete=models.PROTECT,
                                 related_name="referrals_made")
    referred = models.OneToOneField("accounts.Customer", on_delete=models.PROTECT,
                                    related_name="referral_source")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    credit_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(max_length=10, choices=enums.ReferralStatus.choices,
                              default=enums.ReferralStatus.PENDING, db_index=True)
    journal_entry = models.ForeignKey("ledger.JournalEntry", on_delete=models.SET_NULL,
                                      null=True, blank=True, related_name="+")
    granted_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.referrer_id}->{self.referred_id}:{self.status}"


class SavedCampaign(TimeStampedUUIDModel):
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="saved_campaigns")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE,
                                 related_name="+")

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [models.UniqueConstraint(fields=["customer", "campaign"],
                                               name="uniq_saved_customer_campaign")]

    def __str__(self):
        return f"saved:{self.customer_id}:{self.campaign_id}"


class ProductRequest(TimeStampedUUIDModel):
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="product_requests")
    product_text = models.CharField(max_length=200)
    link = models.URLField(max_length=500, blank=True)
    photo_url = models.URLField(max_length=500, blank=True)
    willing_price = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    quantity = models.PositiveIntegerField(null=True, blank=True)
    # Duplicates are merged by staff into one demand entry (the group's head).
    group = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="members")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="product_requests")
    expires_at = models.DateTimeField(null=True, blank=True)    # kept 90 days
    status = models.CharField(max_length=12, choices=enums.ProductRequestStatus.choices,
                              default=enums.ProductRequestStatus.OPEN, db_index=True)

    def __str__(self):
        return f"request:{self.product_text[:30]}"


class RestockSubscription(TimeStampedUUIDModel):
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="restock_subscriptions")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE,
                                 null=True, blank=True, related_name="+")
    product = models.ForeignKey("catalog.Product", on_delete=models.CASCADE,
                                null=True, blank=True, related_name="+")
    channel = models.CharField(max_length=10, default="sms")

    def __str__(self):
        return f"restock:{self.customer_id}"


class SupportThread(TimeStampedUUIDModel):
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="support_threads")
    order = models.ForeignKey("orders.Order", on_delete=models.SET_NULL, null=True, blank=True,
                              related_name="+")
    subject = models.CharField(max_length=160)
    status = models.CharField(max_length=10, choices=enums.SupportStatus.choices,
                              default=enums.SupportStatus.OPEN, db_index=True)
    topic = models.CharField(max_length=12, blank=True)   # delivery|refund|address|damaged|payment|other
    refund = models.ForeignKey("finance.Refund", on_delete=models.SET_NULL, null=True,
                               blank=True, related_name="support_threads")
    last_activity_at = models.DateTimeField(null=True, blank=True, db_index=True)
    assigned_to = models.ForeignKey("accounts.StaffUser", on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name="assigned_threads")

    def __str__(self):
        return f"thread:{self.subject[:30]}"


class SupportMessage(TimeStampedUUIDModel):
    thread = models.ForeignKey(SupportThread, on_delete=models.CASCADE, related_name="messages")
    author_type = models.CharField(max_length=10, choices=enums.AuthorType.choices)
    author_staff = models.ForeignKey("accounts.StaffUser", on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="+")
    body = models.TextField()
    kind = models.CharField(max_length=8, default="text")        # text | event | action
    action = models.JSONField(default=dict, blank=True)          # structured card (staff)
    attachments = models.JSONField(default=list, blank=True)     # [{url, name, content_type, size}]
    client_id = models.CharField(max_length=64, blank=True)      # optimistic-send echo
    read_at = models.DateTimeField(null=True, blank=True)        # read by the other side

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("created_at",)

    def __str__(self):
        return f"msg:{self.thread_id}:{self.author_type}"


class CustomerNote(TimeStampedUUIDModel):
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="notes")
    author = models.ForeignKey("accounts.StaffUser", on_delete=models.SET_NULL,
                               null=True, blank=True, related_name="+")
    body = models.TextField()

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("-created_at",)

    def __str__(self):
        return f"note:{self.customer_id}"


class SecureFormLink(TimeStampedUUIDModel):
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="secure_links")
    purpose = models.CharField(max_length=30, default="update_payout")
    token = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)

    def is_valid(self):
        from django.utils import timezone
        return self.used_at is None and self.expires_at > timezone.now()

    def __str__(self):
        return f"link:{self.purpose}:{self.customer_id}"


class CustomerAddress(TimeStampedUUIDModel):
    """A saved delivery address. delivery_fee is what staff charge for it."""

    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE,
                                 related_name="addresses")
    label = models.CharField(max_length=40, blank=True)        # "Home", "Shop"
    recipient_name = models.CharField(max_length=120, blank=True)
    notes = models.CharField(max_length=255, blank=True)       # "Blue gate, call on arrival"
    line1 = models.CharField(max_length=160)
    line2 = models.CharField(max_length=160, blank=True)
    area = models.CharField(max_length=80, blank=True)
    city = models.CharField(max_length=80, blank=True)
    region = models.CharField(max_length=60, blank=True)
    contact_phone = models.CharField(max_length=20, blank=True)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    is_default = models.BooleanField(default=False)

    class Meta(TimeStampedUUIDModel.Meta):
        ordering = ("-is_default", "-created_at")

    def as_ship_to(self):
        return {k: v for k, v in {
            "address_id": str(self.id), "label": self.label, "line1": self.line1,
            "recipient_name": self.recipient_name, "notes": self.notes,
            "line2": self.line2, "area": self.area, "city": self.city, "region": self.region,
            "phone": self.contact_phone}.items() if v}


class FunnelEvent(models.Model):
    """One storefront funnel step by one visitor (conversion report). Posted by
    the storefront (shop/events/); `checkout_reached` is also logged by the
    server when a buyer submits checkout. visitor_key = customer id when signed
    in, else the app's device id - steps count distinct visitor_keys."""

    EVENTS = (("campaign_view", "Campaign view"), ("detail_open", "Opened detail"),
              ("join_sheet_start", "Started join sheet"),
              ("checkout_reached", "Reached checkout"))

    id = models.BigAutoField(primary_key=True)
    event = models.CharField(max_length=20, choices=EVENTS)
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.CASCADE,
                                 related_name="funnel_events")
    visitor_key = models.CharField(max_length=64)
    customer = models.ForeignKey("accounts.Customer", on_delete=models.SET_NULL, null=True,
                                 blank=True, related_name="+")
    channel = models.CharField(max_length=16, blank=True)   # whatsapp/sms/organic/referral
    device = models.CharField(max_length=10, blank=True)    # android/ios/web
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        indexes = [models.Index(fields=["event", "created_at"],
                                name="engagement__event_2b1d0c_idx"),
                   models.Index(fields=["campaign", "event"],
                                name="engagement__campaig_8f3e41_idx")]


class ProductReview(TimeStampedUUIDModel):
    """A verified buyer's review: one per delivered order, about the product, so
    it carries over to every later group buy of the same product. Ops can hide
    one (abuse, private details); hidden reviews stay for the record."""

    order = models.OneToOneField("orders.Order", on_delete=models.CASCADE, related_name="review")
    customer = models.ForeignKey("accounts.Customer", on_delete=models.CASCADE, related_name="reviews")
    product = models.ForeignKey("catalog.Product", on_delete=models.CASCADE, related_name="reviews")
    campaign = models.ForeignKey("campaigns.Campaign", on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="reviews")
    rating = models.PositiveSmallIntegerField()
    body = models.TextField(max_length=1000, blank=True)
    photos = models.JSONField(default=list, blank=True)        # up to 4 Cloudinary URLs (our folder only)
    status = models.CharField(max_length=10, default="published",
                              choices=[("published", "Published"), ("hidden", "Hidden")])
    hidden_reason = models.CharField(max_length=200, blank=True)

    class Meta(TimeStampedUUIDModel.Meta):
        constraints = [models.CheckConstraint(condition=models.Q(rating__gte=1, rating__lte=5),
                                              name="review_rating_1_to_5")]
        indexes = [models.Index(fields=["product", "status", "-created_at"], name="review_product_idx")]
