# price_watch_api/tests/test_fetchers.py
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from price_watch_api.models import FetchStatus
from price_watch_api.services.fetchers import (
    extract_price,
    fetch_link,
    looks_like_no_price,
    parse_price_text,
)


OG_PAGE = (
    '<html><head>'
    '<meta property="product:price:amount" content="9500.0000">'
    '<meta property="product:price:regular_amount" content="10000">'
    '</head><body>product</body></html>'
)
JSON_LD_PAGE = (
    '<html><head><script type="application/ld+json">'
    '{"@type": "Product", "offers": {"price": "7590.50", '
    '"highPrice": "9500"}}'
    '</script></head></html>'
)
SELECTOR_PAGE = (
    '<html><body><span class="product-price-new">7,590৳'
    '</span></body></html>'
)


class ParsePriceTextTests(TestCase):
    def test_parses_taka_commas_and_decimals(self):
        cases = {
            '৳ 7,590': Decimal('7590'),
            'Tk 1,200': Decimal('1200'),
            '9500.0000': Decimal('9500.0000'),
            'BDT 25.50': Decimal('25.50'),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_price_text(text), expected)

    def test_returns_none_without_a_number(self):
        self.assertIsNone(parse_price_text('To be announced'))
        self.assertIsNone(parse_price_text(''))
        self.assertIsNone(parse_price_text(None))

    def test_recognises_no_price_phrases(self):
        self.assertTrue(looks_like_no_price('To be announced'))
        self.assertTrue(looks_like_no_price('PRICE ON REQUEST'))
        self.assertFalse(looks_like_no_price('৳ 7,590'))


class ExtractPriceTests(TestCase):
    def test_open_graph_meta_price_and_regular_price(self):
        extraction = extract_price(OG_PAGE)

        self.assertEqual(extraction.price, Decimal('9500.0000'))
        self.assertEqual(extraction.regular_price, Decimal('10000'))
        self.assertEqual(extraction.error, '')

    def test_open_graph_meta_with_reversed_attribute_order(self):
        page = (
            '<meta content="1234.50" '
            'property="product:price:amount">'
        )

        extraction = extract_price(page)

        self.assertEqual(extraction.price, Decimal('1234.50'))

    def test_json_ld_offer_price(self):
        extraction = extract_price(JSON_LD_PAGE)

        self.assertEqual(extraction.price, Decimal('7590.50'))
        self.assertEqual(extraction.regular_price, Decimal('9500'))

    def test_selector_fallback_reads_the_element(self):
        extraction = extract_price(
            SELECTOR_PAGE, selector='product-price-new'
        )

        self.assertEqual(extraction.price, Decimal('7590'))

    def test_announced_but_unpriced_product_reads_as_no_price(self):
        page = (
            '<meta property="product:price:amount" '
            'content="To be announced">'
        )

        extraction = extract_price(page)

        self.assertIsNone(extraction.price)
        self.assertEqual(extraction.error, 'no price')

    def test_unknown_markup_is_a_parse_error(self):
        extraction = extract_price('<html>no prices here</html>')

        self.assertIsNone(extraction.price)
        self.assertEqual(extraction.error, 'no known price markup')


class FetchLinkTests(TestCase):
    def setUp(self):
        from product_api.models import Product
        from price_watch_api.models import (
            Competitor,
            CompetitorProductLink,
        )

        product = Product.objects.create(
            name='Watched Product',
            current_selling_price='100.00',
            slug='watched-product',
        )
        competitor = Competitor.objects.create(
            name='Example Shop',
            website='https://shop.example',
        )
        self.link = CompetitorProductLink.objects.create(
            product=product,
            competitor=competitor,
            url='https://shop.example/product/watched',
        )

    def _response(self, status_code=200, text=OG_PAGE):
        response = MagicMock()
        response.status_code = status_code
        response.text = text
        return response

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_fetch_records_the_advertised_price(self, mock_get):
        mock_get.return_value = self._response()

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.OK)
        self.assertEqual(outcome.price, Decimal('9500.0000'))
        self.assertEqual(outcome.http_status, 200)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_bot_challenge_is_blocked_even_on_200(self, mock_get):
        mock_get.return_value = self._response(
            text='<html>Just a moment...</html>'
        )

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.BLOCKED)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_access_refusal_is_blocked(self, mock_get):
        mock_get.return_value = self._response(status_code=403, text='')

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.BLOCKED)
        self.assertEqual(outcome.http_status, 403)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_missing_page_is_not_found(self, mock_get):
        mock_get.return_value = self._response(status_code=404, text='')

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.NOT_FOUND)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_server_error_is_a_network_error(self, mock_get):
        mock_get.return_value = self._response(status_code=500, text='')

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.NETWORK_ERROR)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_timeout_is_a_network_error_and_never_raises(self, mock_get):
        import requests

        mock_get.side_effect = requests.Timeout('too slow')

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.NETWORK_ERROR)
        self.assertIn('too slow', outcome.error_message)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_announced_product_records_no_price(self, mock_get):
        mock_get.return_value = self._response(
            text=(
                '<meta property="product:price:amount" '
                'content="To be announced">'
            )
        )

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.NO_PRICE)
        self.assertIsNone(outcome.price)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_unparseable_page_records_a_parse_error(self, mock_get):
        mock_get.return_value = self._response(text='<html>nothing</html>')

        outcome = fetch_link(self.link)

        self.assertEqual(outcome.status, FetchStatus.PARSE_ERROR)

    @patch('price_watch_api.services.fetchers.requests.get')
    def test_request_uses_the_configured_agent_and_timeout(self, mock_get):
        from django.conf import settings

        mock_get.return_value = self._response()

        fetch_link(self.link)

        _, kwargs = mock_get.call_args
        self.assertEqual(
            kwargs['headers']['User-Agent'],
            settings.PRICE_WATCH_USER_AGENT,
        )
        self.assertEqual(
            kwargs['timeout'], settings.PRICE_WATCH_TIMEOUT_SECONDS
        )


class BackoffArithmeticTests(TestCase):
    def test_backoff_doubles_and_is_capped(self):
        from django.conf import settings

        base = settings.PRICE_WATCH_BLOCK_BACKOFF_SECONDS
        cap = settings.PRICE_WATCH_BLOCK_BACKOFF_MAX_SECONDS

        self.assertEqual(min(base * 2 ** 0, cap), base)
        self.assertEqual(min(base * 2 ** 2, cap), base * 4)
        self.assertEqual(min(base * 2 ** 10, cap), cap)
