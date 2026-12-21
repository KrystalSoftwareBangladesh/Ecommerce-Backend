# price_watch_api/models/choices.py
from django.db import models


class FetcherType(models.TextChoices):
    """
    How a competitor's product pages are fetched.

    `BROWSER` is reserved for the headless-browser fetcher that will
    cover competitors behind JavaScript bot challenges; nothing in
    Phase 1 produces it.
    """
    DIRECT_HTTP = 'DIRECT_HTTP', 'Direct HTTP'
    BROWSER = 'BROWSER', 'Browser (reserved)'


class FetchStatus(models.TextChoices):
    """
    Outcome of one fetch attempt.

    Every attempt stores a snapshot, so a blocked or failed fetch is a
    visible gap in the price history - never silently missing data.
    """
    OK = 'OK', 'Fetched'
    NO_PRICE = 'NO_PRICE', 'No price published'
    BLOCKED = 'BLOCKED', 'Blocked by the competitor'
    NOT_FOUND = 'NOT_FOUND', 'Page not found'
    PARSE_ERROR = 'PARSE_ERROR', 'Price could not be read'
    NETWORK_ERROR = 'NETWORK_ERROR', 'Network error'
