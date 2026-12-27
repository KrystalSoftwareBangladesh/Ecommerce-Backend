# price_watch_api/services/comparison.py
"""
Per-product competitor price comparison (issue #808).

All arithmetic lives here - clients display the returned deltas and
never recalculate anything. Rows include the fetch status and age, so
a stale or blocked competitor reads as exactly that.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.conf import settings
from django.utils import timezone

from price_watch_api.models import FetchStatus
from product_api.services.pricing import effective_price
from price_watch_api.services.refresh import get_domain_paused_until


def _delta(competitor_price, our_price):
    """(difference, percent) vs our price; None when not comparable.

    Money may arrive as Decimal, str or int (a freshly created model
    instance keeps assigned values unparsed), so both sides are
    coerced; anything unparseable, absent or non-positive reads as
    "not comparable" instead of raising (issue #810).
    """
    if competitor_price is None or our_price is None:
        return None, None
    try:
        competitor_price = Decimal(str(competitor_price))
        our_price = Decimal(str(our_price))
    except (InvalidOperation, ValueError):
        return None, None
    if our_price <= 0:
        return None, None
    difference = competitor_price - our_price
    percent = (difference / our_price * 100).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP
    )
    return difference, percent


def _link_row(link, product):
    snapshots = list(link.price_snapshots.all())
    latest = snapshots[0] if snapshots else None

    difference, percent = (None, None)
    if latest is not None and latest.status == FetchStatus.OK:
        difference, percent = _delta(
            latest.price, effective_price(product)
        )

    fetched_at = latest.fetched_at if latest else None
    is_stale = (
        fetched_at is None
        or (
            timezone.now() - fetched_at
        ).total_seconds() > settings.PRICE_WATCH_REFRESH_INTERVAL_SECONDS
    )
    paused_until = get_domain_paused_until(link.competitor)
    paused = bool(paused_until and paused_until > timezone.now())

    return {
        'competitor_id': link.competitor_id,
        'competitor': link.competitor.name,
        'link_id': link.pk,
        'url': link.url,
        'status': latest.status if latest else None,
        'price': latest.price if latest else None,
        'regular_price': latest.regular_price if latest else None,
        'currency': (
            latest.currency if latest else settings.STORE_CURRENCY
        ),
        'http_status': latest.http_status if latest else None,
        'fetched_at': fetched_at,
        'is_stale': is_stale,
        'is_paused': paused,
        'delta': difference,
        'delta_percent': percent,
    }


def get_product_price_comparison(product):
    """
    Our price next to every linked competitor's latest known price.
    """
    links = product.competitor_links.filter(
        is_active=True, deleted_at__isnull=True,
    ).select_related('competitor').prefetch_related('price_snapshots')

    return {
        'product_id': product.pk,
        'product_name': product.name,
        'product_slug': product.slug,
        'our_price': effective_price(product),
        'competitors': [_link_row(link, product) for link in links],
    }
