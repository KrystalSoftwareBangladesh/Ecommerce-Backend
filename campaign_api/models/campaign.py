# campaign_api/models/campaign.py
from django.db import models
from django.db.models.functions import Lower
from django.utils import timezone

from EcommerceBackend.core.models import (
    SoftDeleteModel, TimeStampedModel, UserStampedModel,
)
from campaign_api.constants import CampaignPhase, CampaignState
from product_api.models.product import DiscountType


class Campaign(TimeStampedModel, UserStampedModel, SoftDeleteModel):
    """A named, scheduled promotion applying one rule to many products."""

    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220)
    description = models.TextField(blank=True)
    note = models.TextField(blank=True)

    state = models.CharField(
        max_length=12,
        choices=CampaignState.choices,
        default=CampaignState.DRAFT,
        db_index=True,
    )
    start_at = models.DateTimeField(null=True, blank=True)
    end_at = models.DateTimeField(null=True, blank=True)

    discount_type = models.CharField(
        max_length=12, choices=DiscountType.choices,
    )
    discount_value = models.DecimalField(max_digits=12, decimal_places=2)

    banners = models.ManyToManyField(
        'banner_api.Banner',
        blank=True,
        related_name='campaigns',
    )
    cms_page = models.ForeignKey(
        'cms_api.CmsPage',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='campaigns',
    )

    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        'user_api.User',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='campaigns_published',
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        'user_api.User',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='campaigns_cancelled',
    )

    class Meta:
        ordering = ['-created_at', '-id']
        permissions = [
            ('publish_campaign', 'Can publish a sales campaign'),
            ('cancel_campaign', 'Can cancel a sales campaign'),
        ]
        constraints = [
            models.UniqueConstraint(
                Lower('slug'), name='unique_campaign_slug_ci',
            ),
            models.CheckConstraint(
                condition=models.Q(discount_value__gt=0),
                name='campaign_discount_value_positive',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(start_at__isnull=True)
                    | models.Q(end_at__isnull=True)
                    | models.Q(end_at__gt=models.F('start_at'))
                ),
                name='campaign_end_after_start',
            ),
        ]
        indexes = [
            models.Index(fields=['state', 'start_at', 'end_at']),
        ]

    def __str__(self):
        return self.name

    def phase(self, now=None):
        return campaign_phase(self, now)


def campaign_phase(campaign, now=None):
    """The phase of ``campaign`` at ``now`` (see ``CampaignPhase``)."""
    if campaign.state == CampaignState.DRAFT:
        return CampaignPhase.DRAFT
    if campaign.state == CampaignState.CANCELLED:
        return CampaignPhase.CANCELLED
    now = now or timezone.now()
    if campaign.start_at is None or campaign.end_at is None:
        return CampaignPhase.DRAFT
    if now < campaign.start_at:
        return CampaignPhase.SCHEDULED
    if now < campaign.end_at:
        return CampaignPhase.LIVE
    return CampaignPhase.ENDED
