from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "platform"

router = DefaultRouter()
router.register("audit", views.AuditLogViewSet, basename="audit")
router.register("export-jobs", views.ExportJobViewSet, basename="export-job")

urlpatterns = [
    path("company/", views.CompanyProfileView.as_view(), name="company-profile"),
    path("settings/", views.SettingsView.as_view(), name="settings"),
    path("settings/schema/", views.SettingsSchemaView.as_view(), name="settings-schema"),
    path("settings/<str:group>/", views.SettingsGroupView.as_view(), name="settings-group"),
    path("analytics/financial/", views.FinancialSummaryView.as_view(), name="analytics-financial"),
    path("analytics/campaigns/", views.CampaignFunnelView.as_view(), name="analytics-campaigns"),
    path("analytics/operations/", views.OperationsSummaryView.as_view(),
         name="analytics-operations"),
    path("uploads/sign/", views.CloudinaryUploadSignView.as_view(), name="uploads-sign"),
    path("import/catalog/", views.CatalogImportView.as_view(), name="import-catalog"),
    path("export/campaigns/", views.ExportCampaignsView.as_view(),
         name="export-campaigns"),
    path("export/audit/", views.AuditExportView.as_view(), name="export-audit"),
    path("export/orders/", views.ExportOrdersView.as_view(), name="export-orders"),
    path("export/customers/", views.ExportCustomersView.as_view(), name="export-customers"),
] + router.urls
