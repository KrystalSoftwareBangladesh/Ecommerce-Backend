# product_api/services/pricing.py
"""
The price a customer sees and pays (issue #955).

``Product.current_selling_price`` is the regular price. A product may carry
one discount (flat or percentage, permanent or scheduled); the *effective
price* is the regular price with the discount applied, when it applies.
It is never stored: it is worked out from the clock on every request, so a
scheduled discount starts and ends exactly on time without a background job.

The rule lives here twice, once for a single ``Product`` in Python
(``effective_price``) and once as a database expression
(``effective_price_expression``) for sorting, filters and price ranges.
Money totals (cart, checkout) must use the Python version so they cannot
differ from an order by a rounding step. ``test_pricing`` keeps the two
in agreement.

A discount applies when:

* it is set (``discount_type`` and ``discount_value``);
* ``discount_starts_at <= now < discount_ends_at`` (a missing date is open
  on that side);
* the product is neither upcoming nor flagged out of stock;
* the discounted price, rounded to 2 decimals (half up), is above 0 and
  below the regular price. Otherwise the regular price is used, never an
  error, because a flat amount can end up above a price staff lowered.
"""
import decimal

from django.db.models import (
    Case, DecimalField, ExpressionWrapper, F, Q, Value, When,
)
from django.db.models.functions import Round
from django.db.models.lookups import GreaterThan, LessThan
from django.utils import timezone

from product_api.models.product import DiscountType

CENT = decimal.Decimal('0.01')
HUNDRED = decimal.Decimal('100')
_MONEY = DecimalField(max_digits=12, decimal_places=2)


def _quantize(amount):
    return amount.quantize(CENT, rounding=decimal.ROUND_HALF_UP)


def discounted_price(price, discount_type, discount_value):
    """
    ``price`` after a discount, rounded to 2 decimals (half up), or
    ``None`` when it does not produce a price above 0 and below ``price``.
    """
    if price is None or discount_value is None:
        return None
    if discount_type == DiscountType.FLAT:
        result = price - discount_value
    elif discount_type == DiscountType.PERCENTAGE:
        result = price - price * discount_value / HUNDRED
    else:
        return None
    result = _quantize(result)
    if result <= 0 or result >= price:
        return None
    return result


def discount_applies(product, now=None):
    """Whether ``product`` is sold below its regular price right now."""
    return _applied_price(product, now or timezone.now()) is not None


def _applied_price(product, now):
    if not product.discount_type:
        return None
    if product.is_upcoming or product.is_out_of_stock:
        return None
    if product.discount_starts_at and product.discount_starts_at > now:
        return None
    if product.discount_ends_at and product.discount_ends_at <= now:
        return None
    return discounted_price(
        product.current_selling_price,
        product.discount_type,
        product.discount_value,
    )


def effective_price(product, now=None):
    """The price to show and charge for ``product`` at ``now``."""
    applied = _applied_price(product, now or timezone.now())
    return product.current_selling_price if applied is None else applied


def discount_percent(product, now=None):
    """
    The saving as a whole percent, rounded down (a 10.5% saving shows as
    10), or ``None`` when no discount applies.
    """
    applied = _applied_price(product, now or timezone.now())
    if applied is None:
        return None
    price = product.current_selling_price
    return int((price - applied) * 100 / price)


def effective_price_expression(prefix='', now=None):
    """
    The same rule as ``effective_price`` as a database expression.

    ``prefix`` reaches the product from another model, for example
    ``'cart_items__product__'``.
    """
    now = now or timezone.now()

    def f(name):
        return F(prefix + name)

    price = f('current_selling_price')
    value = f('discount_value')
    flat = ExpressionWrapper(price - value, output_field=_MONEY)
    percentage = Round(
        ExpressionWrapper(
            price - price * value / Value(HUNDRED),
            output_field=_MONEY,
        ),
        2,
    )
    discounted = Case(
        When(
            Q(**{prefix + 'discount_type': DiscountType.FLAT}),
            then=flat,
        ),
        When(
            Q(**{prefix + 'discount_type': DiscountType.PERCENTAGE}),
            then=percentage,
        ),
        default=Value(None),
        output_field=_MONEY,
    )
    applies = (
        Q(**{prefix + 'discount_type__isnull': False})
        & Q(**{prefix + 'is_upcoming': False})
        & Q(**{prefix + 'is_out_of_stock': False})
        & (
            Q(**{prefix + 'discount_starts_at__isnull': True})
            | Q(**{prefix + 'discount_starts_at__lte': now})
        )
        & (
            Q(**{prefix + 'discount_ends_at__isnull': True})
            | Q(**{prefix + 'discount_ends_at__gt': now})
        )
        & Q(GreaterThan(discounted, Value(decimal.Decimal('0'))))
        & Q(LessThan(discounted, price))
    )
    return Case(
        When(applies, then=discounted),
        default=price,
        output_field=_MONEY,
    )


def with_effective_price(queryset, now=None, name='effective_price'):
    """``queryset`` with each product's effective price as ``name``."""
    return queryset.annotate(**{name: effective_price_expression(now=now)})


def filter_on_sale(queryset, on_sale, now=None):
    """
    Products sold below their regular price now (``on_sale=True``) or at
    their regular price (``False``).
    """
    annotated = queryset.annotate(
        _effective_price=effective_price_expression(now=now),
    )
    below = Q(_effective_price__lt=F('current_selling_price'))
    return annotated.filter(below if on_sale else ~below)
