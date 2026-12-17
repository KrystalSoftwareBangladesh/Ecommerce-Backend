# email_api/models/email_template.py
from django.db import models
from django.db.models.functions import Lower

from EcommerceBackend.core.models import (
    SoftDeleteModel,
    TimeStampedModel,
    UserStampedModel,
)


class EmailTemplate(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """
    A reusable email (subject + HTML body) with placeholders
    (`{first_name}`, `{full_name}`, `{store}`), the starting point of an
    email campaign. Placeholders are validated by
    `email_api.services.templates`.
    """

    name = models.CharField(max_length=120)
    subject = models.CharField(max_length=255)
    body = models.TextField()

    class Meta:
        ordering = ["name", "id"]
        verbose_name = "Email template"
        verbose_name_plural = "Email templates"
        constraints = [
            # Case-insensitive, deleted templates included, so a name
            # always points at one template.
            models.UniqueConstraint(
                Lower("name"), name="unique_email_template_name_ci"),
        ]

    def __str__(self):
        return self.name
