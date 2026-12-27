import datetime

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from campaign_api.constants import CampaignState
from campaign_api.models import CampaignProduct
from campaign_api.tests.helpers import (
    D, HOUR, make_campaign, make_live, make_product,
)
from product_api.models import Product
from product_api.services.pricing import (
    SOURCE_CAMPAIGN, SOURCE_PRODUCT_DISCOUNT, SOURCE_REGULAR,
    discount_applies, discount_percent, effective_price, filter_on_sale,
    live_campaign_rows_prefetch, resolve_price, with_effective_price,
)


class CampaignPriceTests(TestCase):
    def setUp(self):
        self.now = timezone.now()

    def test_a_live_campaign_sets_the_price(self):
        product = make_product()
        make_live([product], value='20')
        result = resolve_price(product, self.now)
        self.assertEqual(result.price, D('800.00'))
        self.assertEqual(result.source, SOURCE_CAMPAIGN)
        self.assertEqual(result.campaign.name, 'Live Sale')
        self.assertEqual(discount_percent(product, self.now), 20)
        self.assertTrue(discount_applies(product, self.now))

    def test_campaign_beats_a_cheaper_own_discount(self):
        product = make_product(
            discount_type='FLAT', discount_value=D('500'),
        )
        make_live([product], value='10')
        self.assertEqual(effective_price(product, self.now), D('900.00'))

    def test_own_discount_applies_again_after_the_campaign(self):
        product = make_product(
            discount_type='FLAT', discount_value=D('500'),
        )
        make_live([product], value='10')
        later = self.now + 3 * HOUR
        fresh = Product.objects.get(pk=product.pk)
        result = resolve_price(fresh, later)
        self.assertEqual(result.source, SOURCE_PRODUCT_DISCOUNT)
        self.assertEqual(result.price, D('500.00'))

    def test_before_start_and_after_end_use_the_regular_price(self):
        product = make_product()
        make_live([product])
        for moment in (self.now - 2 * HOUR, self.now + 2 * HOUR):
            fresh = Product.objects.get(pk=product.pk)
            self.assertEqual(
                resolve_price(fresh, moment).source, SOURCE_REGULAR)

    def test_window_edges(self):
        product = make_product()
        campaign = make_live([product])
        for moment, source in (
            (campaign.start_at, SOURCE_CAMPAIGN),
            (campaign.end_at - datetime.timedelta(seconds=1),
             SOURCE_CAMPAIGN),
            (campaign.end_at, SOURCE_REGULAR),
        ):
            fresh = Product.objects.get(pk=product.pk)
            self.assertEqual(resolve_price(fresh, moment).source, source)

    def test_upcoming_and_out_of_stock_are_never_discounted(self):
        for flag in ('is_upcoming', 'is_out_of_stock'):
            product = make_product(name=flag, **{flag: True})
            make_live([product], name=f'S {flag}')
            self.assertEqual(
                resolve_price(product, self.now).source, SOURCE_REGULAR)

    def test_a_rule_that_does_not_lower_the_price_is_ignored(self):
        product = make_product(price='100.00')
        make_live([product], rule='FLAT', value='150')
        self.assertEqual(
            resolve_price(product, self.now).source, SOURCE_REGULAR)

    def test_a_cancelled_or_draft_campaign_does_not_apply(self):
        product = make_product()
        campaign = make_live([product])
        campaign.state = CampaignState.CANCELLED
        campaign.save()
        fresh = Product.objects.get(pk=product.pk)
        self.assertEqual(resolve_price(fresh, self.now).source,
                         SOURCE_REGULAR)

    def test_a_per_product_override_replaces_the_rule(self):
        product = make_product()
        campaign = make_live([product], value='10')
        CampaignProduct.objects.filter(campaign=campaign).update(
            override_type='FLAT', override_value=D('300'),
        )
        fresh = Product.objects.get(pk=product.pk)
        self.assertEqual(effective_price(fresh, self.now), D('700.00'))

    def test_campaign_end_is_the_price_end(self):
        product = make_product()
        campaign = make_live([product])
        self.assertEqual(
            resolve_price(product, self.now).ends_at, campaign.end_at)


class SqlAgreementTests(TestCase):
    """The SQL expression must give the same price as the Python rule."""

    def test_python_and_sql_agree(self):
        now = timezone.now()
        a = make_product('a', '999.00')
        b = make_product('b', '1000.00', discount_type='FLAT',
                         discount_value=D('500'))
        c = make_product('c', '100.00')
        d = make_product('d', '1000.00', is_upcoming=True)
        e = make_product('e', '1000.00', is_out_of_stock=True)
        f = make_product('f', '1000.00')
        g = make_product('g', '1000.00')
        make_product('h', '1000.00')
        make_live([a], name='A', rule='PERCENTAGE', value='7.5')
        make_live([b], name='B', rule='PERCENTAGE', value='10')
        make_live([c], name='C', rule='FLAT', value='150')
        make_live([d, e], name='DE', rule='PERCENTAGE', value='10')
        live_override = make_live([f], name='F', rule='PERCENTAGE',
                                  value='10')
        CampaignProduct.objects.filter(campaign=live_override).update(
            override_type='FLAT', override_value=D('123.45'),
        )
        past = make_campaign(
            name='Past', start=now - 3 * HOUR, end=now - 2 * HOUR,
            state=CampaignState.PUBLISHED, products=[g],
        )
        CampaignProduct.objects.create(campaign=past, product=g)
        future = make_campaign(
            name='Future', start=now + HOUR, end=now + 2 * HOUR,
            state=CampaignState.PUBLISHED, products=[g],
        )
        CampaignProduct.objects.create(campaign=future, product=g)

        queryset = Product.objects.prefetch_related(
            live_campaign_rows_prefetch(now))
        sql = {p.pk: p.effective_price for p in with_effective_price(
            Product.objects.all(), now)}
        self.assertEqual(len(sql), 8)
        for product in queryset:
            self.assertEqual(
                effective_price(product, now), sql[product.pk],
                product.name,
            )
        self.assertEqual(sql[a.pk], D('924.08'))
        self.assertEqual(sql[b.pk], D('900.00'))
        self.assertEqual(sql[c.pk], D('100.00'))
        self.assertEqual(sql[f.pk], D('876.55'))
        self.assertEqual(sql[g.pk], D('1000.00'))

    def test_on_sale_filter_counts_campaign_products(self):
        on = make_product('on')
        make_product('off')
        make_live([on])
        self.assertEqual(
            list(filter_on_sale(Product.objects.all(), True)), [on])
        self.assertEqual(
            filter_on_sale(Product.objects.all(), False).count(), 1)


class QueryCountTests(TestCase):
    def test_prefetch_removes_per_product_queries(self):
        products = [make_product(f'p{i}') for i in range(5)]
        make_live(products)
        now = timezone.now()
        loaded = list(Product.objects.prefetch_related(
            live_campaign_rows_prefetch(now)))
        with CaptureQueriesContext(connection) as ctx:
            for product in loaded:
                effective_price(product, now)
                discount_percent(product, now)
        self.assertEqual(len(ctx), 0)

    def test_a_missed_prefetch_is_still_correct(self):
        product = make_product()
        make_live([product])
        fresh = Product.objects.get(pk=product.pk)
        self.assertEqual(effective_price(fresh), D('900.00'))
