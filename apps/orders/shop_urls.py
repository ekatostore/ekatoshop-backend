from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "shop_orders"

router = DefaultRouter()
router.register("orders", views.ShopOrderViewSet, basename="shop-order")

urlpatterns = [
    path("checkout/quote/", views.QuoteView.as_view(), name="checkout-quote"),
    path("payments/<str:reference>/", views.ShopPaymentView.as_view(), name="payment-status"),
    path("payments/<str:reference>/otp/", views.ShopPaymentOtpView.as_view(),
         name="payment-otp"),
    path("payment-methods/", views.SavedCardView.as_view(), name="payment-methods"),
    path("payment-methods/momo/", views.AddMomoView.as_view(), name="payment-method-momo"),
    path("payment-methods/card/", views.AddCardView.as_view(), name="payment-method-card"),
    path("payment-methods/verifications/<str:reference>/", views.MethodVerificationView.as_view(),
         name="payment-method-verification"),
    path("payment-methods/verifications/<str:reference>/otp/",
         views.MethodVerificationView.as_view(), name="payment-method-verification-otp"),
    path("payment-methods/<uuid:card_id>/", views.SavedCardDetailView.as_view(),
         name="payment-method-detail"),
] + router.urls
