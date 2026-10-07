from django.urls import path
from rest_framework.routers import DefaultRouter

from apps.accounts import views_payout as payout_views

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
    path("payout-number/", payout_views.PayoutNumberView.as_view(), name="payout-number"),
    path("payout-number/start/", payout_views.PayoutNumberStartView.as_view(), name="payout-number-start"),
    path("payout-number/confirm/", payout_views.PayoutNumberConfirmView.as_view(), name="payout-number-confirm"),
    path("security/lock/", payout_views.LockAccountView.as_view(), name="lock-account"),
    path("security/step-up/start/", payout_views.StepUpStartView.as_view(), name="step-up-start"),
    path("security/step-up/confirm/", payout_views.StepUpConfirmView.as_view(), name="step-up-confirm"),
    path("account/export/", payout_views.ExportDataView.as_view(), name="account-export"),
    path("account/activity/", payout_views.AccountActivityView.as_view(), name="account-activity"),
    path("account/delete/start/", payout_views.DeleteAccountStartView.as_view(), name="account-delete-start"),
    path("account/delete/confirm/", payout_views.DeleteAccountConfirmView.as_view(), name="account-delete-confirm"),
    path("events/", views.FunnelEventsView.as_view(), name="funnel-events"),
    path("refund-policy/", views.RefundPolicyView.as_view(), name="refund-policy"),
    path("stats/", views.ShopStatsView.as_view(), name="shop-stats"),
    path("regions/", views.RegionsView.as_view(), name="shop-regions"),
    path("delivery-fee/", views.DeliveryFeePreviewView.as_view(), name="shop-delivery-fee"),
    path("uploads/sign/", views.ShopUploadSignView.as_view(), name="shop-upload-sign"),
    path("config/", views.ShopConfigView.as_view(), name="shop-config"),
    path("me/summary/", views.ShopMeSummaryView.as_view(), name="shop-me-summary"),
] + router.urls
