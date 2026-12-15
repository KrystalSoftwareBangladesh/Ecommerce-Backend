# sms_api/models/sms_log.py
from django.db import models

from EcommerceBackend.core.models import TimeStampedModel
from user_api.models import User

from sms_api.constants import SenderType, SmsStatus, SmsType


class SmsLog(TimeStampedModel):
    """
    One SMS to one recipient, and everything the gateway said about it.

    `message` is stored as sent. A future message type carrying a
    secret (a login code) must store a redacted copy instead.
    """

    sms_type = models.CharField(
        max_length=50,
        choices=SmsType.choices,
        db_index=True,
    )
    status = models.PositiveSmallIntegerField(
        choices=SmsStatus.choices,
        default=SmsStatus.PENDING,
        db_index=True,
    )
    recipient = models.CharField(
        max_length=30,
        help_text="Normalised phone (EcommerceBackend/core/phone.py).",
    )
    message = models.TextField()
    sender_type = models.CharField(
        max_length=20,
        choices=SenderType.choices,
        default=SenderType.MASKED,
        help_text="Whether the message goes out with the sender ID.",
    )
    provider = models.CharField(max_length=50)
    provider_message_id = models.CharField(
        max_length=100,
        blank=True,
        db_index=True,
    )
    provider_status = models.CharField(
        max_length=20,
        blank=True,
        help_text="Status code the gateway returned for the send.",
    )
    provider_response = models.JSONField(default=dict, blank=True)
    delivery_report = models.JSONField(
        default=dict,
        blank=True,
        help_text="Raw answer of the last delivery-status check.",
    )
    delivery_checked_at = models.DateTimeField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    sent_at = models.DateTimeField(null=True, blank=True, db_index=True)
    related_user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sms_logs",
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sent_sms_logs",
    )
    campaign = models.ForeignKey(
        "sms_api.SmsCampaign",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sms_logs",
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "SMS log"
        verbose_name_plural = "SMS logs"
        indexes = [
            models.Index(
                fields=["sms_type", "status"],
                name="sms_log_type_status_idx",
            ),
            models.Index(
                fields=["recipient", "created_at"],
                name="sms_log_rec_created_idx",
            ),
        ]
        permissions = [
            ("send_test_sms", "Can send a test SMS"),
            ("check_sms_delivery", "Can check SMS delivery status"),
        ]

    def __str__(self):
        return f"{self.sms_type} → {self.recipient}"
