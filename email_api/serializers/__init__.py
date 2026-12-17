# email_api/serializers/__init__.py
from .email_template import (
    EmailTemplatePreviewRequestSerializer,
    EmailTemplatePreviewSerializer,
    EmailTemplateSerializer,
)
from .email_verification import (
    EmailVerificationConfirmResponseSerializer,
    EmailVerificationConfirmSerializer,
    EmailVerificationStatusResponseSerializer,
)
from .order_notification_recipient import (
    OrderNotificationRecipientDetailSerializer,
    OrderNotificationRecipientListSerializer,
    OrderNotificationRecipientWriteSerializer,
)


__all__ = [
    'EmailTemplatePreviewRequestSerializer',
    'EmailTemplatePreviewSerializer',
    'EmailTemplateSerializer',
    'EmailVerificationConfirmResponseSerializer',
    'EmailVerificationConfirmSerializer',
    'EmailVerificationStatusResponseSerializer',
    'OrderNotificationRecipientDetailSerializer',
    'OrderNotificationRecipientListSerializer',
    'OrderNotificationRecipientWriteSerializer',
]
