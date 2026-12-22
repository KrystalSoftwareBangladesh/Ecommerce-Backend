# analytics_api/urls/v1.py
from rest_framework.routers import DefaultRouter

from analytics_api.views import v1


router = DefaultRouter()

router.register(
    r'analytics',
    v1.AnalyticsViewSet,
    basename='analytics',
)

urlpatterns = []
urlpatterns += router.urls
