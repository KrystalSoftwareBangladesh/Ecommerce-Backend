# campaign_api/models/campaign_product.py
from django.db import models

from product_api.models.product import DiscountType


class CampaignProduct(models.Model):
    """A product in a published campaign: the stored result of the
    selection, rebuilt on publish and on refresh. The rule itself is read
    from the campaign, so editing a scheduled campaign applies at once;
    only a per-product override is copied here."""

    campaign = models.ForeignKey(
        'campaign_api.Campaign',
        on_delete=models.CASCADE,
        related_name='campaign_products',
    )
    product = models.ForeignKey(
        'product_api.Product',
        on_delete=models.CASCADE,
        related_name='campaign_products',
    )
    override_type = models.CharField(
        max_length=12, choices=DiscountType.choices, blank=True, default='',
    )
    override_value = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
    )
    is_manual = models.BooleanField(default=False)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(
                fields=['campaign', 'product'],
                name='unique_campaign_product',
            ),
        ]
        indexes = [models.Index(fields=['product', 'campaign'])]

    def __str__(self):
        return f'{self.product_id} in campaign {self.campaign_id}'
