"""Two campaigns publishing the same product at once: only one gets it.

Needs real row locks (PostgreSQL); SQLite ignores ``select_for_update``,
so the test is skipped there.
"""
import threading
import time
from unittest import mock

from django.db import connection, connections
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from campaign_api.models import CampaignProduct
from campaign_api.services import publishing
from campaign_api.tests.helpers import HOUR, make_campaign, make_product
from user_api.models import User


@skipUnlessDBFeature('has_select_for_update')
class ConcurrentPublishTests(TransactionTestCase):
    def test_only_one_of_two_simultaneous_publishes_gets_the_product(self):
        user = User.objects.create_user(
            username='racer', email='racer@example.com', password='x-1234')
        shared = make_product('Shared')
        now = timezone.now()
        first = make_campaign(
            name='First', products=[shared], start=now + HOUR,
            end=now + 3 * HOUR)
        own = make_product('Own')
        second = make_campaign(
            name='Second', products=[shared, own], start=now + 2 * HOUR,
            end=now + 4 * HOUR)
        real = publishing.find_conflicts
        outcomes = {}

        def slow_for_first(*args, **kwargs):
            # Hold the product lock long enough for the other thread to
            # reach the same product and have to wait for it.
            result = real(*args, **kwargs)
            if threading.current_thread().name == 'first':
                time.sleep(1.0)
            return result

        def run(campaign):
            try:
                _, outcome = publishing.publish(
                    campaign=campaign, user=user)
                outcomes[campaign.name] = outcome
            finally:
                connections.close_all()

        with mock.patch.object(
            publishing, 'find_conflicts', side_effect=slow_for_first,
        ):
            a = threading.Thread(target=run, args=(first,), name='first')
            b = threading.Thread(target=run, args=(second,), name='second')
            a.start()
            time.sleep(0.3)
            b.start()
            a.join(30)
            b.join(30)

        owners = list(CampaignProduct.objects.filter(
            product=shared).values_list('campaign__name', flat=True))
        self.assertEqual(owners, ['First'])
        self.assertEqual(outcomes['First']['left_out'], [])
        self.assertEqual(
            [row['product_name'] for row in outcomes['Second']['left_out']],
            ['Shared'])
        self.assertEqual(
            sorted(CampaignProduct.objects.filter(
                campaign=second).values_list('product__name', flat=True)),
            ['Own'])
        connection.close()
