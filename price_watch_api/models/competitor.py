# price_watch_api/models/competitor.py
from django.db import models

from EcommerceBackend.core.models import (
    TimeStampedModel,
    SoftDeleteModel,
)

from .choices import FetcherType


class Competitor(TimeStampedModel, SoftDeleteModel):
    """
    A competitor shop whose product prices are watched (issue #808).

    Competitors are data managed through the admin - this shared,
    multi-storefront codebase never hardcodes any store. The optional
    price_selector keeps per-competitor extraction rules as data too,
    so a competitor whose markup needs a specific rule can be fixed
    without a deploy.
    """

    name = models.CharField(max_length=200, unique=True)
    website = models.URLField(max_length=300)
    fetcher_type = models.CharField(
        max_length=20,
        choices=FetcherType.choices,
        default=FetcherType.DIRECT_HTTP,
    )
    price_selector = models.CharField(
        max_length=300,
        blank=True,
        help_text=(
            "Optional CSS selector for the price element, used only "
            "when the generic Open Graph / JSON-LD strategies find "
            "nothing."
        ),
    )

    class Meta:
        verbose_name = 'Competitor'
        verbose_name_plural = 'Competitors'
        ordering = ['name']

    def __str__(self):
        return self.name
