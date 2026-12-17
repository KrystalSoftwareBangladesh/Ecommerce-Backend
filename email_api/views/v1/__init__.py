# email_api/views/v1/__init__.py
from .email_contact import EmailContactListViewSet, EmailDoNotMessageViewSet
from .email_log import EmailLogViewSet
from .email_template import EmailTemplateViewSet
from .order_notification_recipient import OrderNotificationRecipientViewSet


__all__ = [
    "EmailContactListViewSet",
    "EmailDoNotMessageViewSet",
    "EmailLogViewSet",
    "EmailTemplateViewSet",
    "OrderNotificationRecipientViewSet",
]
