# email_api/models/email_contact.py
from django.db import models

from EcommerceBackend.core.models import TimeStampedModel
from user_api.models import User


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
