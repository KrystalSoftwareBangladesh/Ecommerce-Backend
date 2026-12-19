# price_watch_api/services/fetchers.py
"""
Fetch a competitor product page and read its published price.

Only the publicly displayed price is read and only price + status are
ever stored - no page content. Requests identify themselves with a
configurable User-Agent and obey a short timeout (issue #808).
"""
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings

from price_watch_api.models import FetchStatus


# Interstitial pages that mean "a bot wall answered", not a product.
BLOCK_MARKERS = (
    'Just a moment...',
    'Attention Required! | Cloudflare',
    'cf-chl-',
    'challenge-platform',
)

# Competitor pages that publish no price yet (e.g. an announced but
# unreleased product) say so in words - that is NO_PRICE, not an error.
NO_PRICE_PHRASES = (
    'to be announced',
    'price on request',
    'call for price',
    'contact for price',
    'out of stock',
    'discontinued',
)

NUMBER_RE = re.compile(r'(\d[\d,]*(?:\.\d+)?)')

OG_PRICE_RE = re.compile(
    r'<meta[^>]+property=["\']product:price:amount["\']'
    r'[^>]+content=["\']([^"\']*)["\']'
    r'|<meta[^>]+content=["\']([^"\']*)["\']'
    r'[^>]+property=["\']product:price:amount["\']',
    re.IGNORECASE,
)
OG_REGULAR_RE = re.compile(
    r'<meta[^>]+property=["\']product:price:regular_amount["\']'
    r'[^>]+content=["\']([^"\']*)["\']'
    r'|<meta[^>]+content=["\']([^"\']*)["\']'
    r'[^>]+property=["\']product:price:regular_amount["\']',
    re.IGNORECASE,
)
JSON_LD_BLOCK_RE = re.compile(
    r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
JSON_LD_PRICE_RE = re.compile(r'"price"\s*:\s*"?([\d.,]+)"?')
JSON_LD_HIGH_PRICE_RE = re.compile(r'"highPrice"\s*:\s*"?([\d.,]+)"?')
SELECTOR_RE_TEMPLATE = (
    r'class=["\'][^"\']*{selector}[^"\']*["\'][^>]*>\s*([^<]+)'
)


@dataclass
class PriceExtraction:
    """The price read from a page, or why none was."""
    price: Decimal = None
    regular_price: Decimal = None
    error: str = ''


@dataclass
class FetchOutcome:
    """Everything one fetch attempt records as a snapshot."""
    status: str
    price: Decimal = None
    regular_price: Decimal = None
    http_status: int = None
    error_message: str = ''


def parse_price_text(text):
    """
    `'৳ 7,590'`, `'9500.0000'`, `'Tk 1,200'` -> Decimal, else None.

    Text that names a no-price situation (\"To be announced\" and
    friends) also returns None - the caller distinguishes the two
    through `looks_like_no_price`.
    """
    if not text:
        return None
    match = NUMBER_RE.search(text)
    if not match:
        return None
    try:
        return Decimal(match.group(1).replace(',', ''))
    except (InvalidOperation, ValueError):
        return None


def looks_like_no_price(text):
    lowered = (text or '').lower()
    return any(phrase in lowered for phrase in NO_PRICE_PHRASES)


def _first_group(match):
    if not match:
        return ''
    for group in match.groups():
        if group:
            return group
    return ''


def extract_price(html, selector=''):
    """
    Read the advertised price with the generic strategies, in order:

    1. Open Graph ``product:price:amount`` (+ ``regular_amount``),
    2. JSON-LD ``offers.price`` (+ ``highPrice``),
    3. the competitor's configured ``price_selector`` (a class name
       fragment matched against the page - extraction rules live with
       the competitor as data).

    A page whose price text is a no-price phrase yields no price and no
    error; the caller records ``NO_PRICE``.
    """
    og = _first_group(OG_PRICE_RE.search(html))
    if og:
        price = parse_price_text(og)
        regular = _first_group(OG_REGULAR_RE.search(html))
        return PriceExtraction(
            price=price,
            regular_price=parse_price_text(regular),
            error='' if price else (
                'no price' if looks_like_no_price(og) else 'unreadable'
            ),
        )

    for block in JSON_LD_BLOCK_RE.findall(html):
        price_match = JSON_LD_PRICE_RE.search(block)
        if not price_match:
            continue
        price = parse_price_text(price_match.group(1))
        high = _first_group(JSON_LD_HIGH_PRICE_RE.search(block))
        return PriceExtraction(
            price=price,
            regular_price=parse_price_text(high),
            error='' if price else 'unreadable',
        )

    if selector:
        pattern = re.compile(
            SELECTOR_RE_TEMPLATE.format(selector=re.escape(selector)),
            re.IGNORECASE,
        )
        match = pattern.search(html)
        text = match.group(1) if match else ''
        price = parse_price_text(text)
        return PriceExtraction(
            price=price,
            error='' if price else (
                'no price' if looks_like_no_price(text) else 'unreadable'
            ),
        )

    return PriceExtraction(error='no known price markup')


def fetch_link(link):
    """
    One polite GET against a linked competitor product page.

    Never raises: every failure mode becomes a recorded outcome. A bot
    wall (403/429/503 or a challenge interstitial) is ``BLOCKED`` - the
    caller's circuit breaker is expected to back off, never to retry
    harder.
    """
    try:
        response = requests.get(
            link.url,
            headers={
                'User-Agent': settings.PRICE_WATCH_USER_AGENT,
                'Accept': 'text/html,application/xhtml+xml',
            },
            timeout=settings.PRICE_WATCH_TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        return FetchOutcome(
            status=FetchStatus.NETWORK_ERROR,
            error_message=str(exc)[:500],
        )

    if response.status_code in (404, 410):
        return FetchOutcome(
            status=FetchStatus.NOT_FOUND,
            http_status=response.status_code,
            error_message='page not found',
        )
    if response.status_code in (401, 403, 429, 451, 503):
        return FetchOutcome(
            status=FetchStatus.BLOCKED,
            http_status=response.status_code,
            error_message='access refused by the competitor',
        )
    if response.status_code != 200:
        return FetchOutcome(
            status=FetchStatus.NETWORK_ERROR,
            http_status=response.status_code,
            error_message='unexpected HTTP status',
        )

    body = response.text or ''
    if any(marker in body for marker in BLOCK_MARKERS):
        return FetchOutcome(
            status=FetchStatus.BLOCKED,
            http_status=response.status_code,
            error_message='bot challenge page',
        )

    extraction = extract_price(
        body, selector=link.competitor.price_selector,
    )
    if extraction.price is not None:
        return FetchOutcome(
            status=FetchStatus.OK,
            price=extraction.price,
            regular_price=extraction.regular_price,
            http_status=response.status_code,
        )
    if extraction.error == 'no price':
        return FetchOutcome(
            status=FetchStatus.NO_PRICE,
            http_status=response.status_code,
            error_message='no price published',
        )
    return FetchOutcome(
        status=FetchStatus.PARSE_ERROR,
        http_status=response.status_code,
        error_message=extraction.error or 'price could not be read',
    )
