from django.urls import path
from rest_framework.routers import DefaultRouter

from . import views
from .webhooks import ResendWebhookView, SailupWebhookView, TwilioWebhookView

app_name = "notifications"

router = DefaultRouter()
router.register("channel-configs", views.NotificationChannelConfigViewSet, basename="channel")
router.register("templates", views.MessageTemplateViewSet, basename="template")
router.register("translations", views.TemplateTranslationViewSet, basename="translation")
router.register("log", views.NotificationViewSet, basename="notification-log")

urlpatterns = [
    path("drain/", views.DrainOutboxView.as_view(), name="drain"),
    path("audiences/", views.AudiencesView.as_view(), name="audiences"),
    path("pricing/", views.PricingView.as_view(), name="pricing"),
    path("webhooks/resend/", ResendWebhookView.as_view(), name="resend-webhook"),
    path("webhooks/sailup/", SailupWebhookView.as_view(), name="sailup-webhook"),
    path("webhooks/twilio/", TwilioWebhookView.as_view(), name="twilio-webhook"),
] + router.urls
