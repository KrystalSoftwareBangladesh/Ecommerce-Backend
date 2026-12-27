# campaign_api/models/campaign_selection.py
from django.db import models

from campaign_api.constants import SelectionKind
from product_api.models.product import DiscountType


class CampaignSelection(models.Model):
    """One thing the admin picked: a product, category or brand, or a
    product to leave out. A ``PRODUCT`` pick may carry its own override
    of the campaign rule."""

    campaign = models.ForeignKey(
        'campaign_api.Campaign',
        on_delete=models.CASCADE,
        related_name='selections',
    )
    kind = models.CharField(max_length=16, choices=SelectionKind.choices)
    product = models.ForeignKey(
        'product_api.Product',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='+',
    )
    category = models.ForeignKey(
        'category_api.Category',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='+',
    )
    brand = models.ForeignKey(
        'product_api.Brand',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='+',
    )
    include_descendants = models.BooleanField(default=True)
    override_type = models.CharField(
        max_length=12, choices=DiscountType.choices, blank=True, default='',
    )
    override_value = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['campaign', 'kind', 'product'],
                condition=models.Q(product__isnull=False),
                name='unique_campaign_selection_product',
            ),
            models.UniqueConstraint(
                fields=['campaign', 'category'],
                condition=models.Q(category__isnull=False),
                name='unique_campaign_selection_category',
            ),
            models.UniqueConstraint(
                fields=['campaign', 'brand'],
                condition=models.Q(brand__isnull=False),
                name='unique_campaign_selection_brand',
            ),
        ]

    def __str__(self):
        return f'{self.kind} #{self.pk} of campaign {self.campaign_id}'
