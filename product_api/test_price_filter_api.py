"""``min_price`` / ``max_price`` product list filters (issue #971)."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from rest_framework.test import APITestCase

from campaign_api.tests.helpers import make_live
from category_api.models import Category
from product_api.models import (
    Attribute, AttributeValue, Brand, DiscountType, Product,
    ProductAttributeValue,
)

D = Decimal
LIST = '/api/v1/products/'


class ProductPriceFilterTests(APITestCase):
    def setUp(self):
        self.brand = Brand.objects.create(name='Acme', slug='acme')
        self.category = Category.objects.create(name='Cables', slug='cables')
        self.p500 = self.make('P500', '500.00')
        self.p1000 = self.make('P1000', '1000.00')
        self.p2000 = self.make('P2000', '2000.00')

    def make(self, name, price, **kwargs):
        kwargs.setdefault('brand', self.brand)
        product = Product.objects.create(
            name=name, slug=name.lower(), current_selling_price=D(price),
            **kwargs,
        )
        product.categories.add(self.category)
        return product

    def names(self, query):
        response = self.client.get(f'{LIST}?{query}')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            response.data['count'], len(response.data['results']))
        return {row['name'] for row in response.data['results']}

    def test_min_only(self):
        self.assertEqual(self.names('min_price=1000'), {'P1000', 'P2000'})

    def test_max_only(self):
        self.assertEqual(self.names('max_price=1000'), {'P500', 'P1000'})

    def test_both(self):
        self.assertEqual(
            self.names('min_price=501&max_price=1999'), {'P1000'})

    def test_bounds_are_inclusive(self):
        self.assertEqual(
            self.names('min_price=500&max_price=2000'),
            {'P500', 'P1000', 'P2000'})
        self.assertEqual(
            self.names('min_price=1000&max_price=1000'), {'P1000'})

    def test_no_match_returns_nothing(self):
        self.assertEqual(self.names('min_price=5000'), set())

    def test_zero_is_a_valid_bound(self):
        self.assertEqual(
            self.names('min_price=0&max_price=500'), {'P500'})

    def test_decimal_bounds(self):
        self.assertEqual(self.names('max_price=999.99'), {'P500'})

    def test_blank_values_are_ignored(self):
        self.assertEqual(
            self.names('min_price=&max_price='),
            {'P500', 'P1000', 'P2000'})

    def test_invalid_values_are_a_400(self):
        for query in (
            'min_price=abc', 'max_price=abc', 'min_price=-1',
            'max_price=-5', 'min_price=nan', 'max_price=inf',
        ):
            response = self.client.get(f'{LIST}?{query}')
            self.assertEqual(response.status_code, 400, query)

    def test_discounted_price_is_used(self):
        Product.objects.filter(pk=self.p2000.pk).update(
            discount_type=DiscountType.PERCENTAGE, discount_value=D('50'))
        self.assertEqual(self.names('max_price=1000'),
                         {'P500', 'P1000', 'P2000'})
        self.assertEqual(self.names('min_price=1500'), set())

    def test_live_campaign_price_is_used(self):
        make_live([self.p2000], value='60')  # 2000 -> 800
        self.assertEqual(
            self.names('min_price=700&max_price=900'), {'P2000'})
        self.assertEqual(self.names('min_price=1500'), set())

    def test_composes_with_brand_category_and_campaign(self):
        other = Brand.objects.create(name='Other', slug='other')
        self.make('Foreign', '700.00', brand=other)
        make_live([self.p500, self.p2000], value='10')
        self.assertEqual(
            self.names(f'brands={self.brand.id}&min_price=600'),
            {'P1000', 'P2000'})
        self.assertEqual(
            self.names(f'categories={self.category.id}&max_price=700'),
            {'P500', 'Foreign'})
        self.assertEqual(
            self.names('campaign=live-sale&max_price=1000'), {'P500'})
        self.assertEqual(
            self.names('on_sale=true&min_price=1000'), {'P2000'})

    def test_agrees_with_price_range_endpoints(self):
        make_live([self.p1000], value='25')
        bounds = self.client.get(
            f'/api/v1/brands/{self.brand.id}/price-range/').data
        query = (
            f"brands={self.brand.id}&min_price={bounds['min_price']}"
            f"&max_price={bounds['max_price']}")
        self.assertEqual(self.names(query), {'P500', 'P1000', 'P2000'})
        cat = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/').data
        self.assertEqual(
            self.names(
                f"categories={self.category.id}&min_price={cat['min_price']}"
                f"&max_price={cat['max_price']}"),
            {'P500', 'P1000', 'P2000'})


class ProductPriceFilterUpcomingTests(APITestCase):
    def setUp(self):
        self.upcoming = Product.objects.create(
            name='Soon', slug='soon', current_selling_price=D('800.00'),
            is_upcoming=True)
        self.released = Product.objects.create(
            name='Now', slug='now', current_selling_price=D('800.00'))
        self.customer = get_user_model().objects.create_user(
            email='c@example.com', username='cust', password='secret123')
        self.staff = get_user_model().objects.create_user(
            email='s@example.com', username='staff', password='secret123',
            is_staff=True)
        self.staff.user_permissions.add(
            Permission.objects.get(codename='change_product'))

    def names(self, query):
        response = self.client.get(f'{LIST}?{query}')
        self.assertEqual(response.status_code, 200, response.data)
        return {row['name'] for row in response.data['results']}

    def test_anonymous_never_matches_upcoming(self):
        for query in ('min_price=700', 'max_price=900',
                      'min_price=700&max_price=900'):
            self.assertEqual(self.names(query), {'Now'}, query)
        # Without a price filter the upcoming product stays listed.
        self.assertEqual(self.names(''), {'Now', 'Soon'})

    def test_customer_never_matches_upcoming(self):
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.names('min_price=700'), {'Now'})

    def test_user_with_change_product_filters_on_true_value(self):
        self.client.force_authenticate(self.staff)
        self.assertEqual(
            self.names('min_price=700&max_price=900'), {'Now', 'Soon'})
        self.assertEqual(self.names('min_price=900'), set())


class AttributeFacetsPriceFilterTests(APITestCase):
    def test_facets_honour_the_price_filter(self):
        attribute = Attribute.objects.create(name='Color')
        red = AttributeValue.objects.create(attribute=attribute, value='Red')
        for name, price in (('Cheap', '100.00'), ('Dear', '900.00')):
            product = Product.objects.create(
                name=name, slug=name.lower(),
                current_selling_price=D(price))
            ProductAttributeValue.objects.create(product=product, value=red)

        def count(query):
            response = self.client.get(
                f'/api/v1/products/attribute-facets/?{query}')
            self.assertEqual(response.status_code, 200)
            return [v['count'] for f in response.data for v in f['values']]

        self.assertEqual(count(''), [2])
        self.assertEqual(count('max_price=500'), [1])
        self.assertEqual(count('min_price=1000'), [])
