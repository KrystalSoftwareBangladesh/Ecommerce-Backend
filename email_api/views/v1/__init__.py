# email_api/views/v1/__init__.py
from .email_template import EmailTemplateViewSet
from .order_notification_recipient import OrderNotificationRecipientViewSet


__all__ = [
    "EmailTemplateViewSet",
    "OrderNotificationRecipientViewSet",
]
