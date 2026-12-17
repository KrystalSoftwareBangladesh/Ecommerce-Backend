# email_api/models/__init__.py
from .email_log import EmailLog
from .email_template import EmailTemplate
from .email_verification import EmailVerification
from .order_notification_recipient import OrderNotificationRecipient

__all__ = [
    "EmailLog",
    "EmailTemplate",
    "EmailVerification",
    "OrderNotificationRecipient",
]
