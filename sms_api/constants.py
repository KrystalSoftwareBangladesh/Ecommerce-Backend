# sms_api/constants.py
from django.db import models


class SmsStatus(models.IntegerChoices):
    PENDING = 1, "Pending"
    PROCESSING = 2, "Processing"
    # Accepted by the gateway. Delivery to the handset is a separate
    # question, answered by the gateway's delivery report.
    SENT = 3, "Sent"
    FAILED = 4, "Failed"


class SmsType(models.TextChoices):
    TEST = "TEST", "Test"
    PHONE_VERIFICATION = "PHONE_VERIFICATION", "Phone verification"
    WELCOME = "WELCOME", "Welcome"
    CAMPAIGN = "CAMPAIGN", "Campaign"


class SenderType(models.TextChoices):
    # Sent with the configured sender ID (the operator-approved mask).
    MASKED = "MASKED", "Masked"
    # Sent without a sender ID, so the gateway uses its own number.
    NON_MASKED = "NON_MASKED", "Non-masked"


class CampaignStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SCHEDULED = "SCHEDULED", "Scheduled"
    SENDING = "SENDING", "Sending"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"


class AudienceType(models.TextChoices):
    ALL = "ALL", "All customers"
    SELECTED = "SELECTED", "Selected customers"
    # No customers: the audience is the imported contact lists only.
    NONE = "NONE", "No customers (imported lists only)"


class RecipientStatus(models.TextChoices):
    PENDING = "PENDING", "Pending"
    # The message (SmsLog) was created and handed to the send task.
    DISPATCHED = "DISPATCHED", "Dispatched"
    SKIPPED = "SKIPPED", "Skipped"
    CANCELLED = "CANCELLED", "Cancelled"


class SkipReason(models.TextChoices):
    OPTED_OUT = "OPTED_OUT", "Opted out of promotional SMS"
    INACTIVE = "INACTIVE", "Inactive customer"
    NO_PHONE = "NO_PHONE", "No phone number"
    INVALID_PHONE = "INVALID_PHONE", "Invalid phone number"
    DUPLICATE = "DUPLICATE", "Same number as another recipient"
    DO_NOT_MESSAGE = "DO_NOT_MESSAGE", "On the do-not-message list"
