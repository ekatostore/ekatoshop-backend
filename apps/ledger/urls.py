from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "ledger"

router = DefaultRouter()
router.register("accounts", views.LedgerAccountViewSet, basename="account")
router.register("journal", views.JournalEntryViewSet, basename="journal-entry")
router.register("lines", views.JournalLineViewSet, basename="journal-line")

urlpatterns = [
    path("cash-movements/", views.CashMovementsView.as_view(), name="cash-movements"),
] + router.urls
