# campaign_api/constants.py
from django.db import models


class CampaignState(models.TextChoices):
    """Stored state. Scheduled/live/ended are worked out from the clock."""

    DRAFT = 'DRAFT', 'Draft'
    PUBLISHED = 'PUBLISHED', 'Published'
    CANCELLED = 'CANCELLED', 'Cancelled'


class CampaignPhase(models.TextChoices):
    """Computed from the state and the clock, never stored."""

    DRAFT = 'DRAFT', 'Draft'
    SCHEDULED = 'SCHEDULED', 'Scheduled'
    LIVE = 'LIVE', 'Live'
    ENDED = 'ENDED', 'Ended'
    CANCELLED = 'CANCELLED', 'Cancelled'


class SelectionKind(models.TextChoices):
    PRODUCT = 'PRODUCT', 'Product'
    CATEGORY = 'CATEGORY', 'Category'
    BRAND = 'BRAND', 'Brand'
    EXCLUDE_PRODUCT = 'EXCLUDE_PRODUCT', 'Excluded product'


class SkipReason(models.TextChoices):
    UPCOMING = 'UPCOMING', 'Upcoming product'
    OUT_OF_STOCK = 'OUT_OF_STOCK', 'Out of stock'
    AMOUNT_NOT_BELOW_PRICE = (
        'AMOUNT_NOT_BELOW_PRICE', 'Rule does not lower the price',
    )
    IN_OTHER_CAMPAIGN = 'IN_OTHER_CAMPAIGN', 'In another campaign'


# Slugs the public routes use themselves.
RESERVED_SLUGS = {'live', 'public'}
