# campaign_api/services/rules.py
"""Validation of a discount rule, shared by the campaign and overrides."""
import decimal

from rest_framework.exceptions import ValidationError

from product_api.models.product import DiscountType

HUNDRED = decimal.Decimal('100')


def validate_rule(discount_type, discount_value, field='discount_value'):
    """A percentage is above 0 and below 100; a flat amount above 0."""
    if discount_type not in (DiscountType.FLAT, DiscountType.PERCENTAGE):
        raise ValidationError({field: 'Choose FLAT or PERCENTAGE.'})
    if discount_value is None or discount_value <= 0:
        raise ValidationError({field: 'Must be greater than 0.'})
    if discount_type == DiscountType.PERCENTAGE and discount_value >= HUNDRED:
        raise ValidationError(
            {field: 'A percentage must be below 100.'}
        )
