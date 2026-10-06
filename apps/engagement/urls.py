from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "engagement"

router = DefaultRouter()
router.register("addresses", views.CustomerAddressViewSet, basename="customer-address")
router.register("product-requests", views.ProductRequestAdminViewSet,
                basename="admin-product-request")
router.register("support", views.StaffSupportViewSet, basename="staff-support")
router.register("reviews", views.StaffReviewViewSet, basename="staff-review")
router.register("customer-notes", views.CustomerNoteViewSet, basename="customer-note")
router.register("customers", views.CustomerAdminViewSet, basename="admin-customer")

urlpatterns = [
    path("customers/<uuid:customer_id>/payout-link/",
         views.IssuePayoutLinkView.as_view(), name="payout-link"),
] + router.urls
