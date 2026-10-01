from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "fulfillment"

router = DefaultRouter()
router.register("purchase-orders", views.PurchaseOrderViewSet, basename="purchase-order")
router.register("shipments", views.ShipmentViewSet, basename="shipment")
router.register("couriers", views.CourierViewSet, basename="courier")

# Specific action paths first so the router's detail routes don't capture them.
urlpatterns = [
    path("shipments/<uuid:shipment_id>/buyer-notes/", views.ShipmentBuyerNotesView.as_view(),
         name="shipment-buyer-notes"),
    # purchase orders
    path("purchase-orders/issue/", views.IssuePOView.as_view(), name="po-issue"),
    path("purchase-orders/preview/", views.POPreviewView.as_view(), name="po-preview"),
    path("purchase-orders/<uuid:po_id>/pay/", views.RecordSupplierPaymentView.as_view(),
         name="po-pay"),
    path("purchase-orders/<uuid:po_id>/advance-stage/", views.AdvancePOStageView.as_view(),
         name="po-advance"),
    # shipments
    path("shipments/<uuid:shipment_id>/advance-stage/",
         views.AdvanceShipmentStageView.as_view(), name="shipment-advance"),
    path("shipments/<uuid:shipment_id>/exception/",
         views.ShipmentExceptionView.as_view(), name="shipment-exception"),
    path("shipments/<uuid:shipment_id>/last-mile/",
         views.BookLastMileView.as_view(), name="shipment-last-mile"),
    path("shipment-lines/<uuid:line_id>/receive/",
         views.ReceiveShipmentLineView.as_view(), name="shipment-line-receive"),
] + router.urls
