# price_watch_api/tests/test_api.py
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from rest_framework import status
from rest_framework.test import APITestCase

from product_api.models import Product
from price_watch_api.models import (
    Competitor,
    CompetitorProductLink,
    CompetitorPriceSnapshot,
    FetchStatus,
)


COMPETITORS_URL = '/api/v1/price-watch/competitors/'
LINKS_URL = '/api/v1/price-watch/product-links/'


def _prices_url(product):
    return f'/api/v1/price-watch/products/{product.pk}/prices/'


class PriceWatchApiTestBase(APITestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            email='pricewatch@example.com',
            username='pricewatch',
            password='secret123',
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_competitor'),
            Permission.objects.get(codename='add_competitor'),
            Permission.objects.get(codename='change_competitor'),
            Permission.objects.get(codename='delete_competitor'),
            Permission.objects.get(codename='view_competitorproductlink'),
            Permission.objects.get(codename='add_competitorproductlink'),
            Permission.objects.get(codename='change_competitorproductlink'),
            Permission.objects.get(codename='delete_competitorproductlink'),
        )
        self.competitor = Competitor.objects.create(
            name='Example Shop',
            website='https://shop.example',
        )
        self.product = Product.objects.create(
            name='Watched Product',
            current_selling_price='1000.00',
            slug='watched-product',
        )
        self.link = CompetitorProductLink.objects.create(
            product=self.product,
            competitor=self.competitor,
            url='https://shop.example/product/watched',
        )

    def _snapshot(self, status_value=FetchStatus.OK, price='900.00'):
        return CompetitorPriceSnapshot.objects.create(
            link=self.link,
            status=status_value,
            price=Decimal(price) if price else None,
        )


class CompetitorApiTests(PriceWatchApiTestBase):
    def test_staff_can_manage_competitors(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.post(
            COMPETITORS_URL,
            {'name': 'Another Shop', 'website': 'https://another.example'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        response = self.client.get(COMPETITORS_URL)
        self.assertEqual(response.data['count'], 2)

    def test_anonymous_is_rejected(self):
        response = self.client.get(COMPETITORS_URL)

        self.assertEqual(
            response.status_code, status.HTTP_401_UNAUTHORIZED
        )

    def test_duplicate_name_is_rejected_case_insensitively(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.post(
            COMPETITORS_URL,
            {'name': 'example shop', 'website': 'https://x.example'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_is_a_soft_delete(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.delete(
            f'{COMPETITORS_URL}{self.competitor.pk}/'
        )

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.competitor.refresh_from_db()
        self.assertFalse(self.competitor.is_active)
        self.assertIsNotNone(self.competitor.deleted_at)


class ProductLinkApiTests(PriceWatchApiTestBase):
    def test_creating_a_link_never_fetches(self):
        other = Competitor.objects.create(
            name='Other Shop', website='https://other.example'
        )
        self.client.force_authenticate(user=self.staff)

        with patch(
            'price_watch_api.tasks.refresh_link_task.delay'
        ) as mock_delay, patch(
            'price_watch_api.services.refresh.fetch_link'
        ) as mock_fetch:
            response = self.client.post(
                LINKS_URL,
                {
                    'product': self.product.pk,
                    'competitor': other.pk,
                    'url': 'https://other.example/product/second',
                },
                format='json',
            )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        mock_delay.assert_not_called()
        mock_fetch.assert_not_called()
        self.assertFalse(CompetitorPriceSnapshot.objects.exists())

    def test_second_active_link_for_same_competitor_is_rejected(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.post(
            LINKS_URL,
            {
                'product': self.product.pk,
                'competitor': self.competitor.pk,
                'url': 'https://shop.example/product/other',
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_non_http_url_is_rejected(self):
        other = Competitor.objects.create(
            name='Other Shop', website='https://other.example'
        )
        self.client.force_authenticate(user=self.staff)

        response = self.client.post(
            LINKS_URL,
            {
                'product': self.product.pk,
                'competitor': other.pk,
                'url': 'javascript:alert(1)',
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_list_includes_the_latest_snapshot(self):
        self._snapshot()
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(LINKS_URL)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        row = response.data['results'][0]
        self.assertEqual(
            row['latest_snapshot']['price'], '900.00'
        )

    def test_delete_is_a_soft_delete(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.delete(f'{LINKS_URL}{self.link.pk}/')

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.link.refresh_from_db()
        self.assertFalse(self.link.is_active)


class RefreshActionTests(PriceWatchApiTestBase):
    def setUp(self):
        super().setUp()
        self.staff.user_permissions.add(
            Permission.objects.get(
                codename='refresh_competitor_prices'
            ),
        )
        self.client.force_authenticate(user=self.staff)

    def test_refresh_queues_a_background_task(self):
        with patch(
            'price_watch_api.tasks.refresh_link_task.delay'
        ) as mock_delay:
            response = self.client.post(
                f'{LINKS_URL}{self.link.pk}/refresh/'
            )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(
            response.data,
            {'link': self.link.pk, 'status': 'queued'},
        )
        mock_delay.assert_called_once_with(self.link.pk)

    def test_refresh_needs_its_own_permission(self):
        self.staff.user_permissions.clear()
        self.staff.user_permissions.add(
            Permission.objects.get(
                codename='change_competitorproductlink'
            ),
        )

        response = self.client.post(f'{LINKS_URL}{self.link.pk}/refresh/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_snapshots_returns_history_newest_first(self):
        self.client.post(f'{LINKS_URL}{self.link.pk}/refresh/')
        self._snapshot(price='910.00')
        self._snapshot(price='905.00')

        response = self.client.get(f'{LINKS_URL}{self.link.pk}/snapshots/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)
        prices = [row['price'] for row in response.data['results']]
        self.assertEqual(prices[0], '905.00')


class PriceComparisonTests(PriceWatchApiTestBase):
    def test_returns_deltas_status_and_freshness(self):
        self._snapshot(price='900.00')
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(_prices_url(self.product))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['our_price'], '1000.00')
        row = response.data['competitors'][0]
        self.assertEqual(row['price'], '900.00')
        self.assertEqual(row['delta'], '-100.00')
        self.assertEqual(row['delta_percent'], '-10.00')
        self.assertEqual(row['status'], 'OK')
        self.assertFalse(row['is_stale'])
        self.assertFalse(row['is_paused'])

    def test_never_fetched_link_reads_as_stale_without_a_price(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(_prices_url(self.product))

        row = response.data['competitors'][0]
        self.assertIsNone(row['price'])
        self.assertIsNone(row['delta'])
        self.assertIsNone(row['status'])
        self.assertTrue(row['is_stale'])

    def test_blocked_competitor_never_reads_as_a_price(self):
        self._snapshot(status_value=FetchStatus.BLOCKED, price=None)
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(_prices_url(self.product))

        row = response.data['competitors'][0]
        self.assertIsNone(row['price'])
        self.assertEqual(row['status'], 'BLOCKED')
        self.assertTrue(row['is_paused'])

    def test_comparison_is_not_public(self):
        response = self.client.get(_prices_url(self.product))

        self.assertEqual(
            response.status_code, status.HTTP_401_UNAUTHORIZED
        )

    def test_unknown_product_is_a_404(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(
            '/api/v1/price-watch/products/999999/prices/'
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class DeltaCoercionTests(APITestCase):
    """Money may reach the comparison as str/Decimal/int (issue #810)."""

    def _compare(self, competitor_price, our_price):
        from price_watch_api.services.comparison import _delta

        return _delta(competitor_price, our_price)

    def test_string_prices_are_coerced(self):
        difference, percent = self._compare('900.00', '1000.00')

        self.assertEqual(difference, Decimal('-100.00'))
        self.assertEqual(percent, Decimal('-10.00'))

    def test_mixed_decimal_and_int_prices_are_coerced(self):
        difference, percent = self._compare(Decimal('1100.00'), 1000)

        self.assertEqual(difference, Decimal('100.00'))
        self.assertEqual(percent, Decimal('10.00'))

    def test_uncomparable_prices_return_none_instead_of_raising(self):
        for competitor_price, our_price in (
            (None, '1000.00'),
            ('900.00', None),
            ('900.00', '0'),
            ('900.00', 'not-a-price'),
            ('also-not-a-price', '1000.00'),
        ):
            with self.subTest(
                competitor_price=competitor_price, our_price=our_price
            ):
                self.assertEqual(
                    self._compare(competitor_price, our_price),
                    (None, None),
                )

    def test_comparison_endpoint_survives_a_string_price_instance(self):
        from price_watch_api.services import get_product_price_comparison

        product = Product.objects.create(
            name='String Priced Product',
            current_selling_price='1000.00',
            slug='string-priced-product',
        )
        # A freshly created instance keeps assigned values unparsed.
        product.current_selling_price = '1000.00'
        competitor = Competitor.objects.create(
            name='String Price Shop',
            website='https://string.example',
        )
        link = CompetitorProductLink.objects.create(
            product=product,
            competitor=competitor,
            url='https://string.example/product/one',
        )
        CompetitorPriceSnapshot.objects.create(
            link=link,
            status=FetchStatus.OK,
            price=Decimal('900.00'),
        )

        data = get_product_price_comparison(product)

        row = data['competitors'][0]
        self.assertEqual(row['delta'], Decimal('-100.00'))
        self.assertEqual(row['delta_percent'], Decimal('-10.00'))
