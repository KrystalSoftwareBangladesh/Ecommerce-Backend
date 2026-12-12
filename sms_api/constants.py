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
