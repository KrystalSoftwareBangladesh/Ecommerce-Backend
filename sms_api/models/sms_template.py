# sms_api/models/sms_template.py
from django.db import models
from django.db.models.functions import Lower

from EcommerceBackend.core.models import (
    SoftDeleteModel,
    TimeStampedModel,
    UserStampedModel,
)


class SmsTemplate(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """
    A reusable SMS text with placeholders (`{first_name}`, `{full_name}`,
    `{store}`), the starting point of an SMS campaign (issue #704).
    Placeholders are validated by `sms_api.services.templates`.
    """

    name = models.CharField(max_length=120)
    body = models.TextField()

    class Meta:
        ordering = ["name", "id"]
        verbose_name = "SMS template"
        verbose_name_plural = "SMS templates"
        constraints = [
            # Case-insensitive, deleted templates included, so a name
            # always points at one template.
            models.UniqueConstraint(
                Lower("name"), name="unique_sms_template_name_ci"),
        ]

    def __str__(self):
        return self.name
