import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from product_api.models import DiscountType, Product
from product_api.services.pricing import (
    discount_applies,
    discount_percent,
    discounted_price,
    effective_price,
    filter_on_sale,
    with_effective_price,
)

D = Decimal
FLAT = DiscountType.FLAT
PCT = DiscountType.PERCENTAGE


def make(name, price='1000.00', **kwargs):
    return Product.objects.create(
        name=name, current_selling_price=D(price), **kwargs,
    )


class DiscountedPriceTests(TestCase):
    def test_flat_and_percentage(self):
        self.assertEqual(
            discounted_price(D('1000'), FLAT, D('250')), D('750.00'))
        self.assertEqual(
            discounted_price(D('1000'), PCT, D('10')), D('900.00'))

    def test_rounds_half_up_to_two_places(self):
        # 999.00 - 7.5% = 924.075 -> 924.08
        self.assertEqual(
            discounted_price(D('999'), PCT, D('7.5')), D('924.08'))

    def test_a_result_outside_zero_and_the_price_is_none(self):
        self.assertIsNone(discounted_price(D('100'), FLAT, D('100')))
        self.assertIsNone(discounted_price(D('100'), FLAT, D('150')))
        self.assertIsNone(discounted_price(D('100'), FLAT, D('0')))
        self.assertIsNone(discounted_price(D('100'), None, None))
        self.assertIsNone(discounted_price(None, FLAT, D('5')))


class EffectivePriceTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.hour = datetime.timedelta(hours=1)

    def test_no_discount_is_the_regular_price(self):
        product = make('Plain')
        self.assertEqual(effective_price(product, self.now), D('1000.00'))
        self.assertFalse(discount_applies(product, self.now))
        self.assertIsNone(discount_percent(product, self.now))

    def test_a_permanent_discount_applies_now(self):
        product = make(
            'Permanent', discount_type=PCT, discount_value=D('10'))
        self.assertEqual(effective_price(product, self.now), D('900.00'))
        self.assertEqual(discount_percent(product, self.now), 10)

    def test_the_percent_is_rounded_down(self):
        product = make('Odd', price='1000', discount_type=FLAT,
                       discount_value=D('105'))
        self.assertEqual(effective_price(product, self.now), D('895.00'))
        self.assertEqual(discount_percent(product, self.now), 10)

    def test_a_scheduled_discount_runs_from_start_until_end(self):
        start = self.now + self.hour
        end = start + self.hour
        product = make(
            'Scheduled', discount_type=FLAT, discount_value=D('100'),
            discount_starts_at=start, discount_ends_at=end,
        )
        regular = D('1000.00')
        second = datetime.timedelta(seconds=1)
        self.assertEqual(effective_price(product, start - second), regular)
        self.assertEqual(effective_price(product, start), D('900.00'))
        self.assertEqual(effective_price(product, end - second), D('900.00'))
        self.assertEqual(effective_price(product, end), regular)

    def test_upcoming_and_out_of_stock_products_are_not_discounted(self):
        for flag in ('is_upcoming', 'is_out_of_stock'):
            product = make(f'Flag {flag}', discount_type=FLAT,
                           discount_value=D('100'), **{flag: True})
            self.assertEqual(effective_price(product, self.now), D('1000.00'))

    def test_a_flat_discount_above_a_lowered_price_stops_applying(self):
        product = make('Lowered', discount_type=FLAT, discount_value=D('400'))
        product.current_selling_price = D('300.00')
        product.save()
        self.assertEqual(effective_price(product, self.now), D('300.00'))
        self.assertFalse(discount_applies(product, self.now))


class SqlMatchesPythonTests(TestCase):
    def test_the_expression_agrees_with_the_python_rule(self):
        now = timezone.now()
        hour = datetime.timedelta(hours=1)
        make('none')
        make('flat', discount_type=FLAT, discount_value=D('250'))
        make('pct', price='1234.50', discount_type=PCT,
             discount_value=D('12.5'))
        make('future', discount_type=PCT, discount_value=D('50'),
             discount_starts_at=now + hour, discount_ends_at=now + 2 * hour)
        make('past', discount_type=PCT, discount_value=D('50'),
             discount_starts_at=now - 2 * hour, discount_ends_at=now - hour)
        make('live', discount_type=PCT, discount_value=D('50'),
             discount_starts_at=now - hour, discount_ends_at=now + hour)
        make('upcoming', discount_type=FLAT, discount_value=D('1'),
             is_upcoming=True)
        make('oos', discount_type=FLAT, discount_value=D('1'),
             is_out_of_stock=True)
        make('too_big', price='100', discount_type=FLAT,
             discount_value=D('150'))

        for product in with_effective_price(Product.objects.all(), now):
            self.assertEqual(
                product.effective_price, effective_price(product, now),
                product.name,
            )

    def test_on_sale_filter(self):
        make('plain')
        make('sale', discount_type=PCT, discount_value=D('10'))
        make('upcoming', discount_type=PCT, discount_value=D('10'),
             is_upcoming=True)

        def names(on_sale):
            queryset = filter_on_sale(Product.objects.all(), on_sale)
            return sorted(queryset.values_list('name', flat=True))

        self.assertEqual(names(True), ['sale'])
        self.assertEqual(names(False), ['plain', 'upcoming'])


class DiscountConstraintTests(TestCase):
    def assertRejected(self, **fields):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make('Bad', **fields)

    def test_the_database_refuses_inconsistent_discounts(self):
        now = timezone.now()
        self.assertRejected(discount_type=PCT)  # type without value
        self.assertRejected(discount_value=D('5'))  # value without type
        self.assertRejected(discount_type=FLAT, discount_value=D('0'))
        self.assertRejected(discount_type=PCT, discount_value=D('100'))
        self.assertRejected(  # one date only
            discount_type=FLAT, discount_value=D('5'), discount_ends_at=now,
        )
        self.assertRejected(  # end before start
            discount_type=FLAT, discount_value=D('5'),
            discount_starts_at=now, discount_ends_at=now,
        )
