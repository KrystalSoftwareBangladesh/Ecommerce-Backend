# email_api/urls/v1.py
from rest_framework.routers import DefaultRouter

from email_api.views import v1


router = DefaultRouter()

router.register(
    r'email/order-notification-recipients',
    v1.OrderNotificationRecipientViewSet,
    basename='order-notification-recipient',
)
router.register(
    r'email-templates',
    v1.EmailTemplateViewSet,
    basename='email-template',
)
router.register(
    r'email-do-not-message',
    v1.EmailDoNotMessageViewSet,
    basename='email-do-not-message',
)
router.register(
    r'email-contact-lists',
    v1.EmailContactListViewSet,
    basename='email-contact-list',
)
router.register(
    r'email-logs',
    v1.EmailLogViewSet,
    basename='email-log',
)

urlpatterns = []
urlpatterns += router.urls
