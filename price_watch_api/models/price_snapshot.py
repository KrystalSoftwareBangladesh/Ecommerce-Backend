# price_watch_api/models/price_snapshot.py
from django.db import models

from EcommerceBackend.core.models import TimeStampedModel

from .choices import FetchStatus
from .competitor_link import CompetitorProductLink


class CompetitorPriceSnapshot(TimeStampedModel):
    """
    One fetch attempt against a linked competitor product (issue #808).

    Immutable history: price, the regular price when the competitor
    shows a sale, or why no price was recorded. Failures are stored as
    snapshots too, so the price history shows honest gaps.
    """

    link = models.ForeignKey(
        CompetitorProductLink,
        on_delete=models.CASCADE,
        related_name='price_snapshots',
    )
    price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    regular_price = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    currency = models.CharField(max_length=8, default='BDT')
    status = models.CharField(
        max_length=20,
        choices=FetchStatus.choices,
        default=FetchStatus.OK,
    )
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    fetched_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Competitor Price Snapshot'
        verbose_name_plural = 'Competitor Price Snapshots'
        ordering = ['-fetched_at', '-id']
        indexes = [
            models.Index(fields=['link', '-fetched_at']),
        ]

    def __str__(self):
        stamp = self.fetched_at.strftime('%Y-%m-%d %H:%M')
        return f'{self.link} @ {stamp}'
