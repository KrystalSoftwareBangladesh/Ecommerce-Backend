# price_watch_api/models/competitor_link.py
from django.db import models

from EcommerceBackend.core.models import (
    TimeStampedModel,
    UserStampedModel,
    SoftDeleteModel,
)
from product_api.models import Product

from .competitor import Competitor


class CompetitorProductLink(TimeStampedModel, UserStampedModel,
                            SoftDeleteModel):
    """
    A competitor product page linked to one of our products (issue #808).

    Creating or editing a link never fetches anything: the link simply
    becomes due and the background task picks it up in its own window.
    """

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='competitor_links',
    )
    competitor = models.ForeignKey(
        Competitor,
        on_delete=models.CASCADE,
        related_name='product_links',
    )
    url = models.URLField(max_length=500)

    class Meta:
        verbose_name = 'Competitor Product Link'
        verbose_name_plural = 'Competitor Product Links'
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['product', 'competitor'],
                condition=models.Q(
                    is_active=True, deleted_at__isnull=True,
                ),
                name='unique_active_link_per_product_competitor',
            ),
        ]
        indexes = [
            models.Index(fields=['competitor', 'is_active']),
        ]
        permissions = [
            (
                'refresh_competitor_prices',
                'Can queue a competitor price refresh',
            ),
        ]

    def __str__(self):
        return f'{self.product.name} vs {self.competitor.name}'
