# email_api/views/v1/__init__.py
from .email_campaign import EmailCampaignViewSet
from .email_contact import EmailContactListViewSet, EmailDoNotMessageViewSet
from .email_log import EmailLogViewSet
from .email_template import EmailTemplateViewSet
from .order_notification_recipient import OrderNotificationRecipientViewSet
from .unsubscribe import EmailUnsubscribeView


__all__ = [
    "EmailCampaignViewSet",
    "EmailContactListViewSet",
    "EmailDoNotMessageViewSet",
    "EmailLogViewSet",
    "EmailTemplateViewSet",
    "OrderNotificationRecipientViewSet",
    "EmailUnsubscribeView",
]
