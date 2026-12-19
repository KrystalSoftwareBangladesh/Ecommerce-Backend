# price_watch_api/services/refresh.py
"""
Background refresh of competitor prices (issue #808).

Hard rules, agreed with the client:

- **Nothing ever fetches inside a request.** Creating or editing a link
  does not fetch; the link simply becomes due and this service picks it
  up "in free time" (the optional fetch window).
- **Frequency is the block risk**, so every run is rate-limited: a
  per-domain delay with jitter, a per-run batch cap, a per-day ceiling,
  staleness-only fetching, and a circuit breaker that pauses a domain
  whose last attempts failed - the fetcher never retries harder when
  blocked. All limits come from env.py settings.
- Every attempt records a snapshot, so history shows honest gaps.
"""
import logging
import random
import time
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Max, Q
from django.utils import timezone

from price_watch_api.models import (
    Competitor,
    CompetitorProductLink,
    CompetitorPriceSnapshot,
    FetchStatus,
)
from price_watch_api.services.fetchers import fetch_link

logger = logging.getLogger(__name__)

FAILING_STATUSES = (FetchStatus.BLOCKED, FetchStatus.NETWORK_ERROR)


def in_fetch_window(now=None):
    """
    True when the configured free-time window allows fetching.

    No window configured means "any time". The window is in the
    server's local hours and may wrap midnight (22-6).
    """
    start = settings.PRICE_WATCH_WINDOW_START_HOUR
    end = settings.PRICE_WATCH_WINDOW_END_HOUR
    if start is None or end is None:
        return True
    hour = (now or timezone.localtime()).hour
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


def get_domain_paused_until(competitor):
    """
    The circuit breaker, derived from the competitor's own history.

    Consecutive failing attempts (blocked / network errors) pause the
    domain for `PRICE_WATCH_BLOCK_BACKOFF_SECONDS`, doubling per
    failure up to a week. Returns None when the domain is not paused.
    """
    statuses = CompetitorPriceSnapshot.objects.filter(
        link__competitor=competitor,
        status__in=FAILING_STATUSES,
    ).order_by('-fetched_at', '-id')
    latest_failing = statuses.first()
    if latest_failing is None:
        return None

    failures = 0
    for status, in CompetitorPriceSnapshot.objects.filter(
        link__competitor=competitor,
    ).order_by('-fetched_at', '-id').values_list('status')[:25]:
        if status in FAILING_STATUSES:
            failures += 1
        else:
            break
    if not failures:
        return None

    backoff = settings.PRICE_WATCH_BLOCK_BACKOFF_SECONDS * (
        2 ** (failures - 1)
    )
    backoff = min(backoff, settings.PRICE_WATCH_BLOCK_BACKOFF_MAX_SECONDS)
    return latest_failing.fetched_at + timedelta(seconds=backoff)


def collect_due_links():
    """
    Plan one run: every stale active link the limits allow today.

    Returns ``{'due': [...], 'paused': {competitor_id: until},
    'daily_capped': [competitor_id]}``.
    """
    now = timezone.now()
    stale_before = now - timedelta(
        seconds=settings.PRICE_WATCH_REFRESH_INTERVAL_SECONDS
    )
    daily_since = now - timedelta(hours=24)
    daily_used = dict(
        CompetitorPriceSnapshot.objects.filter(
            fetched_at__gte=daily_since,
        ).values_list('link__competitor_id').annotate(n=Count('id'))
    )

    plan = {'due': [], 'paused': {}, 'daily_capped': []}
    competitors = Competitor.objects.filter(
        is_active=True, deleted_at__isnull=True,
    ).order_by('name')
    for competitor in competitors:
        paused_until = get_domain_paused_until(competitor)
        if paused_until and paused_until > now:
            plan['paused'][competitor.id] = paused_until
            continue

        used = daily_used.get(competitor.id, 0)
        if used >= settings.PRICE_WATCH_DAILY_LIMIT:
            plan['daily_capped'].append(competitor.id)
            continue

        links = CompetitorProductLink.objects.filter(
            competitor=competitor,
            is_active=True,
            deleted_at__isnull=True,
        ).annotate(
            last_fetch=Max('price_snapshots__fetched_at'),
        ).filter(
            Q(last_fetch__isnull=True) | Q(last_fetch__lt=stale_before),
        ).order_by('last_fetch', 'id')

        room = min(
            settings.PRICE_WATCH_BATCH_LIMIT,
            settings.PRICE_WATCH_DAILY_LIMIT - used,
        )
        plan['due'].extend(list(links[:room]))
    return plan


def record_snapshot(link, outcome):
    """Every fetch attempt becomes history - failures included."""
    return CompetitorPriceSnapshot.objects.create(
        link=link,
        price=outcome.price,
        regular_price=outcome.regular_price,
        status=outcome.status,
        http_status=outcome.http_status,
        error_message=(outcome.error_message or '')[:2000],
    )


def _paced_fetch(link, last_request_at):
    """Fetch one link, waiting so the domain is never hammered."""
    elapsed = time.monotonic() - (last_request_at or 0.0)
    delay = settings.PRICE_WATCH_MIN_DELAY_SECONDS
    wait = delay + random.uniform(0, 3) - elapsed
    if wait > 0:
        time.sleep(wait)
    outcome = fetch_link(link)
    record_snapshot(link, outcome)
    return outcome, time.monotonic()


def refresh_competitor_prices():
    """
    The scheduled run: fetch every due link once, in free time.

    Returns a summary dict for the task (and for the admin/tests):
    fetched counts per outcome status, skipped domains and whether the
    free-time window was open.
    """
    if not in_fetch_window():
        return {
            'window': 'closed',
            'fetched': 0,
            'paused': {},
            'daily_capped': [],
            'statuses': {},
        }

    plan = collect_due_links()
    statuses = {}
    last_request_at = None
    current_competitor = None
    for link in plan['due']:
        if link.competitor_id != current_competitor:
            current_competitor = link.competitor_id
            last_request_at = None
        outcome, last_request_at = _paced_fetch(link, last_request_at)
        statuses[outcome.status] = statuses.get(outcome.status, 0) + 1

    summary = {
        'window': 'open',
        'fetched': len(plan['due']),
        'paused': {
            str(key): value.isoformat()
            for key, value in plan['paused'].items()
        },
        'daily_capped': plan['daily_capped'],
        'statuses': statuses,
    }
    logger.info('competitor price refresh: %s', summary)
    return summary


def refresh_link_now(link):
    """
    Fetch one link immediately (the admin's queued refresh).

    Manual is deliberate, so the free-time window does not apply - but
    the circuit breaker still does: a paused domain is not hammered
    even by hand.
    """
    paused_until = get_domain_paused_until(link.competitor)
    if paused_until and paused_until > timezone.now():
        return {'link': link.id, 'status': 'paused', 'until': paused_until}
    outcome, _ = _paced_fetch(link, None)
    return {
        'link': link.id,
        'status': outcome.status,
        'price': outcome.price,
        'fetched_at': timezone.now(),
    }
