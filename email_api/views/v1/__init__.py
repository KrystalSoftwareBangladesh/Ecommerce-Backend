# email_api/views/v1/__init__.py
from .email_contact import EmailDoNotMessageViewSet
from .email_template import EmailTemplateViewSet
from .order_notification_recipient import OrderNotificationRecipientViewSet


__all__ = [
    "EmailDoNotMessageViewSet",
    "EmailTemplateViewSet",
    "OrderNotificationRecipientViewSet",
]
