from rest_framework.routers import DefaultRouter

from . import views

app_name = "catalog"

router = DefaultRouter()
router.register("duty-classes", views.DutyClassViewSet, basename="duty-class")
router.register("categories", views.CategoryViewSet, basename="category")
router.register("suppliers", views.SupplierViewSet, basename="supplier")
router.register("products", views.ProductViewSet, basename="product")
router.register("product-media", views.ProductMediaViewSet, basename="product-media")

urlpatterns = router.urls
