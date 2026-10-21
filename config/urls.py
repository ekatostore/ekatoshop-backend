from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
)

from apps.common.views import health, health_deep
from apps.engagement.views import ConsumePayoutLinkView

urlpatterns = [
    path("health/", health, name="health"),
    path("health/deep/", health_deep, name="health-deep"),
    path("api/v1/auth/", include("apps.accounts.urls")),
    path("api/v1/catalog/", include("apps.catalog.urls")),
    path("api/v1/campaigns/", include("apps.campaigns.urls")),
    path("api/v1/shop/", include(("apps.campaigns.shop_urls", "shop"))),
    path("api/v1/ledger/", include("apps.ledger.urls")),
    path("api/v1/", include("apps.orders.urls")),
    path("api/v1/shop/", include(("apps.orders.shop_urls", "shop_orders"))),
    path("api/v1/fulfillment/", include("apps.fulfillment.urls")),
    path("api/v1/finance/", include("apps.finance.urls")),
    path("api/v1/shop/", include(("apps.finance.shop_urls", "shop_finance"))),
    path("api/v1/engagement/", include("apps.engagement.urls")),
    path("api/v1/notifications/", include("apps.notifications.urls")),
    path("api/v1/platform/", include("apps.platform.urls")),
    path("api/v1/ops/", include("apps.ops.urls")),
    path("api/v1/shop/", include(("apps.notifications.shop_urls", "shop_notifications"))),
    path("api/v1/shop/", include(("apps.engagement.shop_urls", "shop_engagement"))),
    path("api/v1/secure/payout/<str:token>/", ConsumePayoutLinkView.as_view(),
         name="secure-payout"),
]

# Off in production unless switched on (see ADMIN_ENABLED / API_DOCS_ENABLED in settings).
if settings.ADMIN_ENABLED:
    urlpatterns.insert(0, path(settings.ADMIN_URL, admin.site.urls))
if settings.API_DOCS_ENABLED:
    urlpatterns += [
        path("api/v1/schema/", SpectacularAPIView.as_view(), name="schema"),
        path("api/v1/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    ]

