from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "orders"

router = DefaultRouter()
router.register("orders", views.AdminOrderViewSet, basename="order")

urlpatterns = router.urls + [
    path("webhooks/paystack/", views.PaystackWebhookView.as_view(), name="paystack-webhook"),
]
