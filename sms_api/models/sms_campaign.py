# sms_api/models/sms_campaign.py
from django.db import models

from EcommerceBackend.core.models import TimeStampedModel, UserStampedModel
from user_api.models import User

from sms_api.constants import (
    AudienceType,
    SenderType,
    CampaignStatus,
    RecipientStatus,
    SkipReason,
)


class SmsCampaign(TimeStampedModel, UserStampedModel):
    """
    One promotional SMS sent to many customers, batch by batch (issue #706).

    `message` is copied from the template (or typed) at creation, so a later
    template edit never changes a campaign. The audience is fixed when the
    campaign starts (`SmsCampaignRecipient`), not when it is created.
    """

    name = models.CharField(max_length=120)
    template = models.ForeignKey(
        "sms_api.SmsTemplate",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="campaigns",
    )
    message = models.TextField()
    sender_type = models.CharField(
        max_length=20,
        choices=SenderType.choices,
        default=SenderType.MASKED,
        help_text="Masked (sender ID) or non-masked (gateway's own number).",
    )
    audience_type = models.CharField(
        max_length=20,
        choices=AudienceType.choices,
        default=AudienceType.ALL,
    )
    customers = models.ManyToManyField(
        "customer_api.CustomerProfile",
        blank=True,
        related_name="sms_campaigns",
        help_text="The chosen customers when audience_type is SELECTED.",
    )
    contact_lists = models.ManyToManyField(
        "sms_api.SmsContactList",
        blank=True,
        related_name="campaigns",
        help_text="Imported contact lists added to the audience.",
    )
    status = models.CharField(
        max_length=20,
        choices=CampaignStatus.choices,
        default=CampaignStatus.DRAFT,
        db_index=True,
    )
    scheduled_at = models.DateTimeField(null=True, blank=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    next_batch_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text="When the dispatcher may send the next batch.",
    )
    total_recipients = models.PositiveIntegerField(default=0)
    skipped = models.JSONField(
        default=dict,
        blank=True,
        help_text="Customers left out of the audience, by reason.",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "SMS campaign"
        verbose_name_plural = "SMS campaigns"
        permissions = [
            (
                "send_sms_campaign",
                "Can send, schedule, cancel and test-send an SMS campaign",
            ),
        ]

    def __str__(self):
        return self.name


class SmsCampaignRecipient(models.Model):
    """One distinct phone of a started campaign, and what became of it."""

    campaign = models.ForeignKey(
        SmsCampaign,
        on_delete=models.CASCADE,
        related_name="recipients",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sms_campaign_recipients",
    )
    phone = models.CharField(max_length=30)
    # Copied at snapshot time, so sent history survives a deleted list or
    # contact. Only imported contacts have a name here; customers use
    # their account's name.
    is_imported = models.BooleanField(default=False)
    name = models.CharField(max_length=120, blank=True)
    contact_list = models.ForeignKey(
        "sms_api.SmsContactList",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="campaign_recipients",
    )
    status = models.CharField(
        max_length=20,
        choices=RecipientStatus.choices,
        default=RecipientStatus.PENDING,
    )
    skip_reason = models.CharField(
        max_length=20,
        choices=SkipReason.choices,
        blank=True,
    )
    sms_log = models.OneToOneField(
        "sms_api.SmsLog",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="campaign_recipient",
    )
    dispatched_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(
                fields=["campaign", "phone"],
                name="unique_sms_campaign_phone",
            ),
        ]
        indexes = [
            models.Index(
                fields=["campaign", "status", "id"],
                name="sms_camp_recipient_idx",
            ),
        ]

    def __str__(self):
        return f"{self.campaign_id} -> {self.phone}"
