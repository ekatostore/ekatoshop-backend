from django.urls import path

from . import views
from .urls import shop_router

app_name = "shop"
urlpatterns = [
    path("campaigns/by-code/<str:code>/", views.ShopCampaignByCodeView.as_view(),
         name="shop-campaign-by-code"),
] + shop_router.urls + [
    path("categories/", views.ShopCategoryView.as_view(), name="shop-categories"),
    path("categories/<slug:slug>/", views.ShopCategoryDetailView.as_view(), name="shop-category-detail"),
]
