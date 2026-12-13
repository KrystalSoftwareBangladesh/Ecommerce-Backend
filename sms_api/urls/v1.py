# sms_api/urls/v1.py
from rest_framework.routers import DefaultRouter

from sms_api.views import v1

router = DefaultRouter()
router.register(r"sms-logs", v1.SmsLogViewSet, basename="sms-log")
router.register(
    r"sms-campaigns", v1.SmsCampaignViewSet, basename="sms-campaign")
router.register(
    r"sms-contact-lists", v1.SmsContactListViewSet,
    basename="sms-contact-list")
router.register(
    r"sms-do-not-message", v1.SmsDoNotMessageViewSet,
    basename="sms-do-not-message")
router.register(
    r"sms-templates", v1.SmsTemplateViewSet, basename="sms-template")
router.register(
    r"phone-verifications",
    v1.PhoneVerificationViewSet,
    basename="phone-verification",
)

urlpatterns = router.urls
