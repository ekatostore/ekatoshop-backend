from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views

app_name = "finance"

router = DefaultRouter()
router.register("refunds", views.RefundViewSet, basename="refund")
router.register("approvals", views.MoneyApprovalViewSet, basename="money-approval")
router.register("transfers", views.TransferViewSet, basename="transfer")
router.register("settlements", views.SettlementViewSet, basename="settlement")
router.register("reconciliations", views.ReconciliationViewSet, basename="recon")

urlpatterns = [
    path("refunds/run-batch/", views.RunRefundBatchView.as_view(), name="refund-batch"),
    path("daily-report/", views.DailyReportView.as_view(), name="daily-report"),
    path("disputes/", views.DisputeListView.as_view(), name="disputes"),
    path("refunds/<uuid:refund_id>/process/", views.ProcessRefundView.as_view(),
         name="refund-process"),
    path("refunds/<uuid:refund_id>/check-status/", views.CheckRefundView.as_view(),
         name="refund-check-status"),
    path("refunds/<uuid:refund_id>/resolve/", views.ResolveRefundView.as_view(),
         name="refund-resolve"),
    path("refunds/<uuid:refund_id>/approve-number/", views.ApproveRefundNumberView.as_view(),
         name="refund-approve-number"),
    path("reconciliation-lines/<uuid:line_id>/resolve/", views.ResolveReconLineView.as_view(),
         name="recon-line-resolve"),
    path("sweep/", views.OwnerSweepView.as_view(), name="owner-sweep"),
    path("campaigns/<uuid:campaign_id>/fail-and-refund/",
         views.FailAndRefundCampaignView.as_view(), name="fail-and-refund"),
    path("fees/post/", views.PostFeesView.as_view(), name="post-fees"),
] + router.urls
