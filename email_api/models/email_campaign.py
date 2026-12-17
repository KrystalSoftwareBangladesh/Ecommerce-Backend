# email_api/models/email_campaign.py
from django.db import models

from EcommerceBackend.core.models import TimeStampedModel, UserStampedModel
from user_api.models import User

from email_api.constants import (
    AudienceType,
    CampaignStatus,
    RecipientStatus,
    SkipReason,
)


class EmailCampaign(TimeStampedModel, UserStampedModel):
    """
    One promotional email sent to many customers, batch by batch. Mirrors
    `sms_api.SmsCampaign`.

    `subject`/`body` are copied from the template (or typed) at creation,
    so a later template edit never changes a campaign. The audience is
    fixed when the campaign starts (`EmailCampaignRecipient`), not when
    it is created. There is no `sender_type`: that is an SMS
    masked/non-masked gateway concept with no email equivalent.
    """

    name = models.CharField(max_length=120)
    template = models.ForeignKey(
        "email_api.EmailTemplate",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="campaigns",
    )
    subject = models.CharField(max_length=255)
    body = models.TextField()
    audience_type = models.CharField(
        max_length=20,
        choices=AudienceType.choices,
        default=AudienceType.ALL,
    )
    customers = models.ManyToManyField(
        "customer_api.CustomerProfile",
        blank=True,
        related_name="email_campaigns",
        help_text="The chosen customers when audience_type is SELECTED.",
    )
    contact_lists = models.ManyToManyField(
        "email_api.EmailContactList",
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
        verbose_name = "Email campaign"
        verbose_name_plural = "Email campaigns"
        permissions = [
            (
                "send_email_campaign",
                "Can send, schedule, cancel and test-send an email "
                "campaign",
            ),
        ]

    def __str__(self):
        return self.name


class EmailCampaignRecipient(models.Model):
    """One distinct address of a started campaign, and what became of
    it."""

    campaign = models.ForeignKey(
        EmailCampaign,
        on_delete=models.CASCADE,
        related_name="recipients",
    )
    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="email_campaign_recipients",
    )
    email = models.EmailField()
    # Copied at snapshot time, so sent history survives a deleted list or
    # contact. Only imported contacts have a name here; customers use
    # their account's name.
    is_imported = models.BooleanField(default=False)
    name = models.CharField(max_length=120, blank=True)
    contact_list = models.ForeignKey(
        "email_api.EmailContactList",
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
    email_log = models.OneToOneField(
        "email_api.EmailLog",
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
                fields=["campaign", "email"],
                name="unique_email_campaign_email",
            ),
        ]
        indexes = [
            models.Index(
                fields=["campaign", "status", "id"],
                name="email_camp_recipient_idx",
            ),
        ]

    def __str__(self):
        return f"{self.campaign_id} -> {self.email}"
