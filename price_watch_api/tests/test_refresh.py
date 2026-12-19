# price_watch_api/tests/test_refresh.py
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from product_api.models import Product
from price_watch_api.models import (
    Competitor,
    CompetitorProductLink,
    CompetitorPriceSnapshot,
    FetchStatus,
)
from price_watch_api.services.fetchers import FetchOutcome
from price_watch_api.services.refresh import (
    collect_due_links,
    get_domain_paused_until,
    in_fetch_window,
    record_snapshot,
    refresh_competitor_prices,
    refresh_link_now,
)


class RefreshTestBase(TestCase):
    def setUp(self):
        self.product = Product.objects.create(
            name='Watched Product',
            current_selling_price='100.00',
            slug='watched-product',
        )
        self.competitor = Competitor.objects.create(
            name='Example Shop',
            website='https://shop.example',
        )
        self.link = self._link('https://shop.example/product/watched')

    def _link(self, url):
        slug = url.rstrip('/').rsplit('/', 1)[-1]
        product = Product.objects.create(
            name=f'Product {slug}',
            current_selling_price='100.00',
            slug=f'product-{slug}',
        )
        return CompetitorProductLink.objects.create(
            product=product,
            competitor=self.competitor,
            url=url,
        )

    def _snapshot(self, link, status=FetchStatus.OK, age_seconds=0):
        snapshot = CompetitorPriceSnapshot.objects.create(
            link=link,
            status=status,
            price=Decimal('10.00') if status == FetchStatus.OK else None,
        )
        if age_seconds:
            when = timezone.now() - timedelta(seconds=age_seconds)
            CompetitorPriceSnapshot.objects.filter(
                pk=snapshot.pk
            ).update(fetched_at=when)
        return snapshot


class DueLinkTests(RefreshTestBase):
    def test_never_fetched_link_is_due(self):
        plan = collect_due_links()

        self.assertIn(self.link, plan['due'])

    def test_fresh_link_is_not_due_but_stale_link_is(self):
        fresh = self._link('https://shop.example/product/fresh')
        self._snapshot(fresh, age_seconds=60)
        self._snapshot(self.link, age_seconds=60 * 60 * 48)

        plan = collect_due_links()

        self.assertIn(self.link, plan['due'])
        self.assertNotIn(fresh, plan['due'])

    @override_settings(PRICE_WATCH_BATCH_LIMIT=1)
    def test_batch_cap_limits_one_domain_per_run(self):
        self._link('https://shop.example/product/other')

        plan = collect_due_links()

        self.assertEqual(len(plan['due']), 1)

    @override_settings(PRICE_WATCH_DAILY_LIMIT=1)
    def test_daily_cap_stops_a_domain(self):
        self._snapshot(self.link, age_seconds=60 * 60)

        plan = collect_due_links()

        self.assertEqual(plan['due'], [])
        self.assertIn(self.competitor.id, plan['daily_capped'])

    def test_paused_domain_is_skipped_with_its_until_time(self):
        self._snapshot(self.link, status=FetchStatus.BLOCKED)

        plan = collect_due_links()

        self.assertEqual(plan['due'], [])
        self.assertIn(self.competitor.id, plan['paused'])


class CircuitBreakerTests(RefreshTestBase):
    def test_no_failures_means_no_pause(self):
        self._snapshot(self.link, status=FetchStatus.OK)

        self.assertIsNone(get_domain_paused_until(self.competitor))

    def test_one_failure_pauses_for_the_base_backoff(self):
        self._snapshot(self.link, status=FetchStatus.BLOCKED)

        paused_until = get_domain_paused_until(self.competitor)

        self.assertIsNotNone(paused_until)
        self.assertGreater(paused_until, timezone.now())

    def test_consecutive_failures_back_off_exponentially(self):
        self._snapshot(self.link, status=FetchStatus.BLOCKED)
        first = get_domain_paused_until(self.competitor)
        self._snapshot(
            self.link, status=FetchStatus.NETWORK_ERROR, age_seconds=1
        )

        second = get_domain_paused_until(self.competitor)

        self.assertGreater(second, first)

    def test_a_success_resets_the_breaker(self):
        # The success must be the newest attempt: the breaker looks at
        # the trailing run of failures.
        self._snapshot(
            self.link, status=FetchStatus.BLOCKED, age_seconds=60
        )
        self._snapshot(self.link, status=FetchStatus.OK)

        self.assertIsNone(get_domain_paused_until(self.competitor))


class FetchWindowTests(TestCase):
    def test_no_window_configured_always_allows(self):
        self.assertTrue(in_fetch_window())

    @override_settings(
        PRICE_WATCH_WINDOW_START_HOUR=1,
        PRICE_WATCH_WINDOW_END_HOUR=6,
    )
    def test_window_allows_only_inside_hours(self):
        self.assertFalse(in_fetch_window(datetime(2026, 1, 1, 8)))
        self.assertTrue(in_fetch_window(datetime(2026, 1, 1, 3)))

    @override_settings(
        PRICE_WATCH_WINDOW_START_HOUR=22,
        PRICE_WATCH_WINDOW_END_HOUR=6,
    )
    def test_window_can_wrap_midnight(self):
        self.assertTrue(in_fetch_window(datetime(2026, 1, 1, 23)))
        self.assertTrue(in_fetch_window(datetime(2026, 1, 1, 4)))
        self.assertFalse(in_fetch_window(datetime(2026, 1, 1, 12)))


@override_settings(PRICE_WATCH_MIN_DELAY_SECONDS=0)
class RefreshRunTests(RefreshTestBase):
    @override_settings(
        PRICE_WATCH_WINDOW_START_HOUR=1,
        PRICE_WATCH_WINDOW_END_HOUR=2,
    )
    def test_closed_window_fetches_nothing(self):
        with patch(
            'price_watch_api.services.refresh.fetch_link'
        ) as mock_fetch:
            summary = refresh_competitor_prices()

        mock_fetch.assert_not_called()
        self.assertEqual(summary['window'], 'closed')
        self.assertEqual(summary['fetched'], 0)

    def test_run_fetches_due_links_and_records_history(self):
        with patch(
            'price_watch_api.services.refresh.fetch_link',
            return_value=FetchOutcome(
                status=FetchStatus.OK, price=Decimal('9.50'),
            ),
        ) as mock_fetch:
            summary = refresh_competitor_prices()

        self.assertEqual(mock_fetch.call_count, 1)
        self.assertEqual(summary['fetched'], 1)
        self.assertEqual(summary['statuses'], {FetchStatus.OK: 1})
        snapshot = self.link.price_snapshots.get()
        self.assertEqual(snapshot.price, Decimal('9.50'))
        self.assertEqual(snapshot.status, FetchStatus.OK)

    def test_failed_fetches_are_stored_as_history(self):
        with patch(
            'price_watch_api.services.refresh.fetch_link',
            return_value=FetchOutcome(
                status=FetchStatus.BLOCKED,
                http_status=403,
                error_message='access refused by the competitor',
            ),
        ):
            refresh_competitor_prices()

        snapshot = self.link.price_snapshots.get()
        self.assertEqual(snapshot.status, FetchStatus.BLOCKED)
        self.assertEqual(snapshot.http_status, 403)

    def test_manual_refresh_fetches_one_link(self):
        with patch(
            'price_watch_api.services.refresh.fetch_link',
            return_value=FetchOutcome(
                status=FetchStatus.OK, price=Decimal('9.50'),
            ),
        ) as mock_fetch:
            result = refresh_link_now(self.link)

        self.assertEqual(mock_fetch.call_count, 1)
        self.assertEqual(result['status'], FetchStatus.OK)

    def test_manual_refresh_respects_the_breaker(self):
        self._snapshot(self.link, status=FetchStatus.BLOCKED)

        with patch(
            'price_watch_api.services.refresh.fetch_link'
        ) as mock_fetch:
            result = refresh_link_now(self.link)

        mock_fetch.assert_not_called()
        self.assertEqual(result['status'], 'paused')

    def test_snapshot_helper_never_raises_on_long_errors(self):
        outcome = FetchOutcome(
            status=FetchStatus.NETWORK_ERROR,
            error_message='x' * 5000,
        )

        snapshot = record_snapshot(self.link, outcome)

        self.assertEqual(len(snapshot.error_message), 2000)


class RefreshTaskTests(RefreshTestBase):
    def test_link_task_handles_a_missing_link(self):
        from price_watch_api.tasks import refresh_link_task

        result = refresh_link_task(999999)

        self.assertEqual(result, {'link': 999999, 'status': 'missing'})

    def test_link_task_refreshes_in_the_background(self):
        from price_watch_api.tasks import refresh_link_task

        with patch(
            'price_watch_api.services.refresh.fetch_link',
            return_value=FetchOutcome(
                status=FetchStatus.OK, price=Decimal('8.00'),
            ),
        ):
            result = refresh_link_task(self.link.id)

        self.assertEqual(result['status'], FetchStatus.OK)
        self.assertEqual(self.link.price_snapshots.count(), 1)
