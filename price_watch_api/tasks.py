# price_watch_api/tasks.py
from celery import shared_task

from price_watch_api.models import CompetitorProductLink
from price_watch_api.services import (
    refresh_competitor_prices,
    refresh_link_now,
)


@shared_task
def refresh_competitor_prices_task():
    """
    Beat entry: fetch due competitor prices in the free-time window.

    A blocked competitor only pauses its own domain - the run never
    fails because one site refuses us (issue #808).
    """
    return refresh_competitor_prices()


@shared_task
def refresh_link_task(link_id):
    """
    The admin's queued refresh (issue #808): one fetch in the background,
    never inside the admin request itself.
    """
    try:
        link = CompetitorProductLink.objects.select_related(
            'competitor',
        ).get(pk=link_id, is_active=True, deleted_at__isnull=True)
    except CompetitorProductLink.DoesNotExist:
        return {'link': link_id, 'status': 'missing'}
    return refresh_link_now(link)
