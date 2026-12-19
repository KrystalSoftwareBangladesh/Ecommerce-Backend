# price_watch_api/urls/v1.py
from rest_framework.routers import DefaultRouter

from price_watch_api.views import v1


router = DefaultRouter()
router.register(
    r'price-watch/competitors',
    v1.CompetitorViewSet,
    basename='price-watch-competitor',
)
router.register(
    r'price-watch/product-links',
    v1.CompetitorProductLinkViewSet,
    basename='price-watch-product-link',
)
router.register(
    r'price-watch/products',
    v1.ProductPriceComparisonViewSet,
    basename='price-watch-product',
)

urlpatterns = []
urlpatterns += router.urls
