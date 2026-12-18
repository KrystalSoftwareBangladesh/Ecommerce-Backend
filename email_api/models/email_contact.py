# email_api/models/email_contact.py
from django.db import models
from django.db.models.functions import Lower

from EcommerceBackend.core.models import (
    SoftDeleteModel,
    TimeStampedModel,
    UserStampedModel,
)
from user_api.models import User


class EmailContactList(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """
    A named list of imported email addresses that are not (necessarily)
    customers, usable as a campaign audience. Importing needs the
    importer to confirm the people agreed to receive promotional email;
    `consent_confirmed`, `source`, `created_by` and `created_at` are the
    record of that. Mirrors `sms_api.SmsContactList`.
    """

    name = models.CharField(max_length=120)
    source = models.CharField(
        max_length=200,
        blank=True,
        help_text="Where the addresses came from, e.g. an event sign-up.",
    )
    consent_confirmed = models.BooleanField(default=False)

    class Meta:
        ordering = ["name", "id"]
        verbose_name = "Email contact list"
        verbose_name_plural = "Email contact lists"
        constraints = [
            # Case-insensitive, deleted lists included, like templates.
            models.UniqueConstraint(
                Lower("name"), name="unique_email_contact_list_name_ci"),
        ]

    def __str__(self):
        return self.name


class EmailContact(models.Model):
    """One imported address (canonical form) and an optional name."""

    contact_list = models.ForeignKey(
        EmailContactList,
        on_delete=models.CASCADE,
        related_name="contacts",
    )
    email = models.EmailField()
    name = models.CharField(max_length=120, blank=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "Email contact"
        verbose_name_plural = "Email contacts"
        constraints = [
            models.UniqueConstraint(
                fields=["contact_list", "email"],
                name="unique_email_contact_list_email",
            ),
        ]
        indexes = [
            models.Index(fields=["email"], name="email_contact_email_idx"),
        ]

    def __str__(self):
        return self.email


class EmailDoNotMessage(TimeStampedModel):
    """
    An address that must never get promotional email, whether it belongs
    to a customer or an imported contact. It never affects transactional
    email (verification, password reset, order emails).
    """

    email = models.EmailField(unique=True)
    note = models.CharField(max_length=200, blank=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="email_do_not_message_added",
    )

    class Meta:
        ordering = ["-created_at", "-id"]
        verbose_name = "Email do-not-email address"
        verbose_name_plural = "Email do-not-email addresses"

    def save(self, *args, **kwargs):
        # One stored form, whatever the path (API, Django admin, shell):
        # a different casing would never match a recipient's address.
        self.email = (self.email or "").strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.email
