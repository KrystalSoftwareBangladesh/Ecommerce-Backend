# sms_api/models/sms_contact.py
from django.db import models
from django.db.models.functions import Lower

from EcommerceBackend.core.models import (
    SoftDeleteModel,
    TimeStampedModel,
    UserStampedModel,
)
from user_api.models import User


class SmsContactList(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """
    A named list of imported phone numbers that are not (necessarily)
    customers, usable as a campaign audience (issue #708). Importing needs
    the importer to confirm the people agreed to receive promotional SMS;
    `consent_confirmed`, `source`, `created_by` and `created_at` are the
    record of that.
    """

    name = models.CharField(max_length=120)
    source = models.CharField(
        max_length=200,
        blank=True,
        help_text="Where the numbers came from, e.g. an event sign-up sheet.",
    )
    consent_confirmed = models.BooleanField(default=False)

    class Meta:
        ordering = ["name", "id"]
        verbose_name = "SMS contact list"
        verbose_name_plural = "SMS contact lists"
        constraints = [
            # Case-insensitive, deleted lists included, like templates.
            models.UniqueConstraint(
                Lower("name"), name="unique_sms_contact_list_name_ci"),
        ]

    def __str__(self):
        return self.name


class SmsContact(models.Model):
    """One imported number (canonical form) and an optional name."""

    contact_list = models.ForeignKey(
        SmsContactList,
        on_delete=models.CASCADE,
        related_name="contacts",
    )
    phone = models.CharField(max_length=30)
    name = models.CharField(max_length=120, blank=True)
    # The consent confirmation of the import that added this number (who,
    # when, from which source): an append to a list can come from another
    # source than the list's own (issue #868).
    consent_source = models.CharField(max_length=200, blank=True)
    consent_confirmed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sms_contact_consents",
    )
    consent_confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "SMS contact"
        verbose_name_plural = "SMS contacts"
        constraints = [
            models.UniqueConstraint(
                fields=["contact_list", "phone"],
                name="unique_sms_contact_list_phone",
            ),
        ]
        indexes = [
            models.Index(fields=["phone"], name="sms_contact_phone_idx"),
        ]

    def __str__(self):
        return self.phone


class SmsDoNotMessage(TimeStampedModel):
    """
    A number that must never get promotional SMS, whether it belongs to a
    customer or an imported contact. It never affects transactional SMS
    (verification codes, welcome, order messages).
    """

    phone = models.CharField(max_length=30, unique=True)
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="sms_do_not_message_added",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "SMS do-not-message number"
        verbose_name_plural = "SMS do-not-message numbers"

    def save(self, *args, **kwargs):
        # One stored form, whatever the path (API, Django admin, shell):
        # a different form would never match a recipient's number.
        from sms_api.services.campaign import canonical_phone
        self.phone = canonical_phone(self.phone) or self.phone
        super().save(*args, **kwargs)

    def __str__(self):
        return self.phone
