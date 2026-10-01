from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "shop_engagement"

router = DefaultRouter()
router.register("saved", views.SavedCampaignViewSet, basename="saved")
router.register("product-requests", views.ProductRequestViewSet, basename="product-request")
router.register("restock", views.RestockSubscriptionViewSet, basename="restock")
router.register("support", views.CustomerSupportViewSet, basename="support")
router.register("addresses", views.ShopAddressViewSet, basename="address")

urlpatterns = [
    path("wallet/", views.WalletView.as_view(), name="wallet"),
    path("referrals/", views.ReferralView.as_view(), name="referrals"),
    path("events/", views.FunnelEventsView.as_view(), name="funnel-events"),
    path("refund-policy/", views.RefundPolicyView.as_view(), name="refund-policy"),
    path("stats/", views.ShopStatsView.as_view(), name="shop-stats"),
    path("regions/", views.RegionsView.as_view(), name="shop-regions"),
    path("delivery-fee/", views.DeliveryFeePreviewView.as_view(), name="shop-delivery-fee"),
    path("uploads/sign/", views.ShopUploadSignView.as_view(), name="shop-upload-sign"),
    path("config/", views.ShopConfigView.as_view(), name="shop-config"),
    path("me/summary/", views.ShopMeSummaryView.as_view(), name="shop-me-summary"),
] + router.urls
