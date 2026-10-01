from rest_framework.routers import DefaultRouter

from . import views

app_name = "campaigns"

admin_router = DefaultRouter()
admin_router.register("fx-rates", views.FxRateViewSet, basename="fx-rate")
admin_router.register("campaigns", views.CampaignViewSet, basename="campaign")
admin_router.register("tiers", views.CampaignTierViewSet, basename="tier")
admin_router.register("images", views.CampaignImageViewSet, basename="image")

shop_router = DefaultRouter()
shop_router.register("campaigns", views.ShopCampaignViewSet, basename="shop-campaign")

urlpatterns = admin_router.urls
