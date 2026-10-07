from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "shop_finance"

router = DefaultRouter()
router.register("refunds", views.CustomerRefundViewSet, basename="shop-refund")

urlpatterns = [
    path("orders/<uuid:order_id>/cancel/", views.CustomerCancelOrderView.as_view(),
         name="order-cancel"),
    path("orders/<uuid:order_id>/cancel/undo/", views.CustomerUndoCancelView.as_view(),
         name="order-cancel-undo"),
] + router.urls
