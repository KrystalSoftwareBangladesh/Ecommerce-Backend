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

Sales campaigns (issue #959) add one step in front: a product in a live
campaign is sold at the campaign price when that applies (the product is
neither upcoming nor out of stock and the price is above 0 and below the
regular price), even when its own discount would be cheaper. Otherwise
the product's own discount applies, then the regular price. A product is
in at most one published campaign at a time, so there is no tie-break
between campaigns. ``resolve_price`` is the one place that decides; the
other Python helpers read it, and the SQL expression mirrors it.
"""
import collections
import decimal

from django.apps import apps
from django.db.models import (
    Case, Count, DecimalField, Exists, ExpressionWrapper, F, IntegerField,
    Max, Min, OuterRef, Prefetch, Q, Subquery, Value, When,
)
from django.db.models.functions import Coalesce, Round
from django.db.models.lookups import Exact, GreaterThan, LessThan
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


PriceResult = collections.namedtuple(
    'PriceResult', ['price', 'source', 'campaign', 'ends_at'],
)

SOURCE_CAMPAIGN = 'CAMPAIGN'
SOURCE_PRODUCT_DISCOUNT = 'PRODUCT_DISCOUNT'
SOURCE_REGULAR = 'REGULAR'

LIVE_CAMPAIGN_ROWS_ATTR = 'live_campaign_rows'


def live_campaign_rows_prefetch(now=None, prefix=''):
    """
    A ``Prefetch`` that loads each product's rows in published campaigns
    that have not ended, so ``resolve_price`` needs no query. Whether a
    campaign has started is decided in Python against the ``now`` given
    to ``resolve_price``, never here. ``prefix`` reaches the product from
    another model, for example ``'product__'``.
    """
    model = apps.get_model('campaign_api', 'CampaignProduct')
    now = now or timezone.now()
    return Prefetch(
        prefix + 'campaign_products',
        queryset=model.objects.filter(
            campaign__state='PUBLISHED',
            campaign__is_active=True,
            campaign__end_at__gt=now,
        ).select_related('campaign'),
        to_attr=LIVE_CAMPAIGN_ROWS_ATTR,
    )


def _campaign_rows(product):
    rows = getattr(product, LIVE_CAMPAIGN_ROWS_ATTR, None)
    if rows is None:
        # Not prefetched: one query, so a missed prefetch costs time but
        # never gives a wrong price.
        model = apps.get_model('campaign_api', 'CampaignProduct')
        rows = list(model.objects.filter(
            product_id=product.pk,
            campaign__state='PUBLISHED',
            campaign__is_active=True,
        ).select_related('campaign'))
        setattr(product, LIVE_CAMPAIGN_ROWS_ATTR, rows)
    return rows


def _live_campaign_row(product, now):
    for row in _campaign_rows(product):
        campaign = row.campaign
        if (
            campaign.state == 'PUBLISHED'
            and campaign.start_at is not None
            and campaign.end_at is not None
            and campaign.start_at <= now < campaign.end_at
        ):
            return row
    return None


def _campaign_applied_price(product, now):
    """``(price, row)`` of the live campaign price, or ``(None, None)``."""
    if product.is_upcoming or product.is_out_of_stock:
        return None, None
    row = _live_campaign_row(product, now)
    if row is None:
        return None, None
    campaign = row.campaign
    if row.override_type and row.override_value is not None:
        discount_type, value = row.override_type, row.override_value
    else:
        discount_type, value = campaign.discount_type, campaign.discount_value
    price = discounted_price(
        product.current_selling_price, discount_type, value,
    )
    if price is None:
        return None, None
    return price, row


def scheduled_campaign(product, now=None):
    """The published campaign this product is in that has not started
    yet (staff see it as "In campaign X"), or ``None``."""
    now = now or timezone.now()
    for row in _campaign_rows(product):
        campaign = row.campaign
        if (
            campaign.state == 'PUBLISHED'
            and campaign.start_at is not None
            and campaign.start_at > now
        ):
            return campaign
    return None


def resolve_price(product, now=None):
    """
    The one decision about what ``product`` costs at ``now``: a
    ``PriceResult`` of the price, its source (``CAMPAIGN``,
    ``PRODUCT_DISCOUNT`` or ``REGULAR``), the live campaign (or ``None``)
    and the moment that price stops applying (the campaign's end, or the
    product discount's end; ``None`` when it never ends or is regular).
    """
    now = now or timezone.now()
    price, row = _campaign_applied_price(product, now)
    if price is not None:
        return PriceResult(
            price, SOURCE_CAMPAIGN, row.campaign, row.campaign.end_at,
        )
    own = _applied_price(product, now)
    if own is not None:
        return PriceResult(
            own, SOURCE_PRODUCT_DISCOUNT, None, product.discount_ends_at,
        )
    return PriceResult(
        product.current_selling_price, SOURCE_REGULAR, None, None,
    )


def discount_applies(product, now=None):
    """Whether ``product`` is sold below its regular price right now."""
    return resolve_price(product, now).source != SOURCE_REGULAR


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
    return resolve_price(product, now).price


def discount_percent(product, now=None):
    """
    The saving as a whole percent, rounded down (a 10.5% saving shows as
    10), or ``None`` when no discount applies.
    """
    result = resolve_price(product, now)
    if result.source == SOURCE_REGULAR:
        return None
    price = product.current_selling_price
    return int((price - result.price) * 100 / price)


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
    own_discount = Case(
        When(applies, then=discounted),
        default=price,
        output_field=_MONEY,
    )
    return Coalesce(
        _campaign_price_expression(prefix, now),
        own_discount,
        output_field=_MONEY,
    )


def _campaign_row_price(regular):
    """
    The price one ``CampaignProduct`` row gives a product whose regular
    price is ``regular`` (an ``OuterRef`` or ``F``): the row's own override
    when it has one, else the campaign's rule. Not yet checked against the
    regular price or the clock.
    """
    value = Case(
        When(
            Q(override_type='') | Q(override_value__isnull=True),
            then=F('campaign__discount_value'),
        ),
        default=F('override_value'),
        output_field=_MONEY,
    )
    kind = Case(
        When(
            Q(override_type='') | Q(override_value__isnull=True),
            then=F('campaign__discount_type'),
        ),
        default=F('override_type'),
    )
    flat = ExpressionWrapper(regular - value, output_field=_MONEY)
    percentage = Round(
        ExpressionWrapper(
            regular - regular * value / Value(HUNDRED),
            output_field=_MONEY,
        ),
        2,
    )
    return Case(
        When(Q(Exact(kind, Value(DiscountType.FLAT))), then=flat),
        When(Q(Exact(kind, Value(DiscountType.PERCENTAGE))),
             then=percentage),
        default=Value(None),
        output_field=_MONEY,
    )


def _campaign_price_expression(prefix, now):
    """
    The live campaign price of the product as a correlated subquery
    (``NULL`` when none applies), so a product is never duplicated the
    way a join would. A product in a published campaign that has not
    started, has ended or is cancelled has no row here.
    """
    model = apps.get_model('campaign_api', 'CampaignProduct')
    regular = OuterRef(prefix + 'current_selling_price')
    rows = model.objects.filter(
        product_id=OuterRef(prefix + 'pk'),
        campaign__state='PUBLISHED',
        campaign__is_active=True,
        campaign__start_at__lte=now,
        campaign__end_at__gt=now,
    ).annotate(
        _campaign_price=_campaign_row_price(regular),
    ).filter(
        _campaign_price__gt=0,
        _campaign_price__lt=regular,
    ).values('_campaign_price')[:1]
    return Case(
        When(
            Q(**{prefix + 'is_upcoming': False})
            & Q(**{prefix + 'is_out_of_stock': False}),
            then=Subquery(rows, output_field=_MONEY),
        ),
        default=Value(None),
        output_field=_MONEY,
    )


def campaign_discounted_count_expression():
    """
    How many of a campaign's stored products the campaign discounts, for a
    queryset of campaigns: the same rule as the price itself (not upcoming,
    not out of stock, a price above zero and below the regular price), so
    the number matches what customers see. One correlated subquery, so a
    page of campaigns costs one query.
    """
    model = apps.get_model('campaign_api', 'CampaignProduct')
    regular = F('product__current_selling_price')
    rows = model.objects.filter(
        campaign_id=OuterRef('pk'),
        product__is_upcoming=False,
        product__is_out_of_stock=False,
    ).annotate(
        _row_price=_campaign_row_price(regular),
    ).filter(
        _row_price__gt=0,
        _row_price__lt=regular,
    ).order_by().values('campaign_id').annotate(
        n=Count('pk'),
    ).values('n')
    return Coalesce(
        Subquery(rows, output_field=IntegerField()), Value(0),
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


def filter_campaign_products(queryset, slug, now=None):
    """
    The products a live campaign discounts now. A campaign stores every
    product its selection matched, but the price rule skips the ones it
    cannot lower (a flat amount reaching zero, a product without a price),
    and upcoming or out-of-stock products are never discounted, so the
    list uses the same campaign price expression as the price itself.
    """
    CampaignProduct = apps.get_model('campaign_api', 'CampaignProduct')
    now = now or timezone.now()
    rows = CampaignProduct.objects.filter(
        product_id=OuterRef('pk'),
        campaign__slug__iexact=slug,
        campaign__state='PUBLISHED',
        campaign__is_active=True,
        campaign__start_at__lte=now,
        campaign__end_at__gt=now,
    )
    return queryset.annotate(
        _campaign_price=_campaign_price_expression('', now),
    ).filter(Exists(rows), _campaign_price__isnull=False)


def get_storefront_price_range(**product_filters):
    """
    Minimum and maximum effective price of the storefront-visible
    products matching ``product_filters`` (issue #969).

    The one rule behind both the category and the brand price range:
    active, non-deleted, non-upcoming products only (an upcoming
    product's price is hidden and must not leak through the filter
    bounds), priced with the same effective price the product list,
    price filter and price sort use. Both values are ``None`` when no
    product qualifies.
    """
    product_model = apps.get_model('product_api', 'Product')
    return product_model.objects.filter(
        is_active=True,
        deleted_at__isnull=True,
        is_upcoming=False,
        **product_filters,
    ).aggregate(
        min_price=Min(effective_price_expression()),
        max_price=Max(effective_price_expression()),
    )
