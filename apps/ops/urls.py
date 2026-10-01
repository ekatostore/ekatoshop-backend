from django.urls import path, re_path
from rest_framework.routers import DefaultRouter

from apps.accounts import views_me as me
from apps.notifications import views_alerts as alerts

from . import views

app_name = "ops"

router = DefaultRouter()
router.register("reports/schedules", views.ReportScheduleViewSet, basename="report-schedule")

# Only the five report slugs match, so reports/schedules/ still reaches the router
# and any other slug is a plain 404.
SLUG = r"(?P<slug>conversion|time-to-moq|campaign-success|categories|refund-rate)"

urlpatterns = [
    path("search/", views.GlobalSearchView.as_view(), name="search"),
    path("reports/", views.ReportsOverviewView.as_view(), name="reports"),
    re_path(rf"^reports/{SLUG}/$", views.ReportDetailView.as_view(), name="report-detail"),
    re_path(rf"^reports/{SLUG}/export/$", views.ReportExportView.as_view(),
            name="report-export"),
    path("customers/<uuid:customer_id>/orders/", views.StaffPlaceOrderView.as_view(),
         name="staff-place-order"),
    # My account
    path("me/account/", me.MyAccountView.as_view(), name="me-account"),
    path("me/email/confirm/", me.ConfirmEmailView.as_view(), name="me-email-confirm"),
    path("me/password/", me.ChangePasswordView.as_view(), name="me-password"),
    path("me/2fa/backup-codes/", me.BackupCodesView.as_view(), name="me-backup-codes"),
    path("me/2fa/method/", me.TwoFactorMethodView.as_view(), name="me-2fa-method"),
    path("me/2fa/verify/", me.TwoFactorVerifyView.as_view(), name="me-2fa-verify"),
    path("me/notifications/", me.MyNotificationsView.as_view(), name="me-notifications"),
    path("me/login-history/", me.LoginHistoryView.as_view(), name="me-login-history"),
    path("me/alerts/", alerts.AlertListView.as_view(), name="me-alerts"),
    path("me/alerts/summary/", alerts.AlertSummaryView.as_view(), name="me-alerts-summary"),
    path("me/alerts/read-all/", alerts.AlertReadAllView.as_view(), name="me-alerts-read-all"),
    path("me/alerts/<uuid:alert_id>/read/", alerts.AlertReadView.as_view(),
         name="me-alert-read"),
] + router.urls
