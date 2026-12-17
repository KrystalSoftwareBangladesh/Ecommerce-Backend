# email_api/constants.py
from django.db import models


class EmailStatus(models.IntegerChoices):
    PENDING = 1, 'Pending'
    PROCESSING = 2, "Processing"
    SENT = 3, 'Sent'
    FAILED = 4, 'Failed'


class EmailType(models.TextChoices):
    WELCOME = 'WELCOME', 'Welcome'
    EMAIL_VERIFICATION = 'EMAIL_VERIFICATION', 'Email Verification'
    PASSWORD_RESET = 'PASSWORD_RESET', 'Password Reset'
    PASSWORD_CHANGED = 'PASSWORD_CHANGED', 'Password Changed'
    ORDER_CONFIRMATION = 'ORDER_CONFIRMATION', 'Order Confirmation'
    ORDER_CANCELLED = 'ORDER_CANCELLED', 'Order Cancelled'
    ORDER_SHIPPED = 'ORDER_SHIPPED', 'Order Shipped'
    ORDER_PLACED_NOTIFICATION = (
        'ORDER_PLACED_NOTIFICATION', 'Order Placed Notification'
    )
    ORDER_CANCELLED_NOTIFICATION = (
        'ORDER_CANCELLED_NOTIFICATION', 'Order Cancelled Notification'
    )
    CAMPAIGN = 'CAMPAIGN', 'Campaign'
    TEST = 'TEST', 'Test'


class CampaignStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    SCHEDULED = 'SCHEDULED', 'Scheduled'
    SENDING = 'SENDING', 'Sending'
    COMPLETED = 'COMPLETED', 'Completed'
    CANCELLED = 'CANCELLED', 'Cancelled'


class AudienceType(models.TextChoices):
    ALL = 'ALL', 'All customers'
    SELECTED = 'SELECTED', 'Selected customers'
    # No customers: the audience is the imported contact lists only.
    NONE = 'NONE', 'No customers (imported lists only)'


class RecipientStatus(models.TextChoices):
    PENDING = 'PENDING', 'Pending'
    # The message (EmailLog) was created and handed to the send task.
    DISPATCHED = 'DISPATCHED', 'Dispatched'
    SKIPPED = 'SKIPPED', 'Skipped'
    CANCELLED = 'CANCELLED', 'Cancelled'


class SkipReason(models.TextChoices):
    OPTED_OUT = 'OPTED_OUT', 'Opted out of promotional email'
    INACTIVE = 'INACTIVE', 'Inactive customer'
    NO_EMAIL = 'NO_EMAIL', 'No email address'
    INVALID_EMAIL = 'INVALID_EMAIL', 'Invalid email address'
    DUPLICATE = 'DUPLICATE', 'Same address as another recipient'
    DO_NOT_MESSAGE = 'DO_NOT_MESSAGE', 'On the do-not-email list'


EMAIL_TEMPLATE_REGISTRY = {
    EmailType.WELCOME: {
        "subject": "Welcome to Best Computer Hub",
        "text": "emails/welcome.txt",
        "html": "emails/welcome.html",
    },
    EmailType.EMAIL_VERIFICATION: {
        "subject": "Verify your email address",
        "text": "emails/email_verification.txt",
        "html": "emails/email_verification.html",
    },
    EmailType.PASSWORD_CHANGED: {
        "subject": "Your password has been changed",
        "text": "emails/password_changed.txt",
        "html": "emails/password_changed.html",
    },
    EmailType.PASSWORD_RESET: {
        "subject": "Reset your Best Computer Hub password",
        "text": "emails/password_reset.txt",
        "html": "emails/password_reset.html",
    },
    EmailType.ORDER_CONFIRMATION: {
        "subject": "We received your Best Computer Hub order",
        "text": "emails/order_confirmation.txt",
        "html": "emails/order_confirmation.html",
    },
    EmailType.ORDER_CANCELLED: {
        "subject": "Your Best Computer Hub order was cancelled",
        "text": "emails/order_cancelled.txt",
        "html": "emails/order_cancelled.html",
    },
    EmailType.ORDER_PLACED_NOTIFICATION: {
        "subject": "New order to process",
        "text": "emails/order_placed_notification.txt",
        "html": "emails/order_placed_notification.html",
    },
    EmailType.ORDER_CANCELLED_NOTIFICATION: {
        "subject": "An order was cancelled",
        "text": "emails/order_cancelled_notification.txt",
        "html": "emails/order_cancelled_notification.html",
    },
}
