# sms_api/urls/v1.py
from rest_framework.routers import DefaultRouter

from sms_api.views import v1

router = DefaultRouter()
router.register(r"sms-logs", v1.SmsLogViewSet, basename="sms-log")

urlpatterns = router.urls
