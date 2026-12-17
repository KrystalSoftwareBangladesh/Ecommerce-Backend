# email_api/models/__init__.py
from .email_campaign import EmailCampaign, EmailCampaignRecipient
from .email_contact import EmailContact, EmailContactList, EmailDoNotMessage
from .email_log import EmailLog
from .email_template import EmailTemplate
from .email_verification import EmailVerification
from .order_notification_recipient import OrderNotificationRecipient

__all__ = [
    "EmailCampaign",
    "EmailCampaignRecipient",
    "EmailContact",
    "EmailContactList",
    "EmailDoNotMessage",
    "EmailLog",
    "EmailTemplate",
    "EmailVerification",
    "OrderNotificationRecipient",
]
