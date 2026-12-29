"""Brand page endpoints (issue #969)."""
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APITestCase

from campaign_api.tests.helpers import make_live
from category_api.models import Category
from product_api.models import (
    Attribute, AttributeValue, Brand, Product, ProductAttributeValue,
)

D = Decimal
BRANDS = '/api/v1/brands/'


def make_product(name, brand, price='1000.00', categories=(), **kwargs):
    product = Product.objects.create(
        name=name, brand=brand, current_selling_price=D(price), **kwargs,
    )
    for category in categories:
        product.categories.add(category)
    return product


def make_category(name, parent=None, **kwargs):
    return Category.objects.create(
        name=name, slug=name.lower().replace(' ', '-'), parent=parent,
        **kwargs,
    )


class BrandPriceRangeTests(APITestCase):
    def setUp(self):
        self.brand = Brand.objects.create(name='Acme', slug='acme')
        self.other = Brand.objects.create(name='Other', slug='other')

    def get(self, brand=None):
        brand = brand or self.brand
        return self.client.get(f'{BRANDS}{brand.id}/price-range/')

    def test_public_min_max_by_id_and_slug(self):
        make_product('A', self.brand, '700.00')
        make_product('B', self.brand, '1500.00')
        make_product('Elsewhere', self.other, '10.00')

        response = self.get()
        by_slug = self.client.get(f'{BRANDS}acme/price-range/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['brand_id'], self.brand.id)
        self.assertEqual(D(str(response.data['min_price'])), D('700.00'))
        self.assertEqual(D(str(response.data['max_price'])), D('1500.00'))
        self.assertEqual(by_slug.data, response.data)

    def test_empty_brand_returns_nulls(self):
        response = self.get()

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['min_price'])
        self.assertIsNone(response.data['max_price'])

    def test_upcoming_inactive_and_deleted_products_are_excluded(self):
        make_product('Ok', self.brand, '800.00')
        make_product('Soon', self.brand, '1.00', is_upcoming=True)
        make_product('Off', self.brand, '2.00', is_active=False)
        gone = make_product('Gone', self.brand, '3.00')
        Product.objects.filter(pk=gone.pk).update(
            deleted_at=timezone.now(),
        )

        response = self.get()

        self.assertEqual(D(str(response.data['min_price'])), D('800.00'))
        self.assertEqual(D(str(response.data['max_price'])), D('800.00'))

    def test_uses_the_product_discount_price(self):
        make_product('Deal', self.brand, '1000.00',
                     discount_type='PERCENTAGE', discount_value=D('50'))
        make_product('Plain', self.brand, '700.00')

        response = self.get()

        self.assertEqual(D(str(response.data['min_price'])), D('500.00'))
        self.assertEqual(D(str(response.data['max_price'])), D('700.00'))

    def test_uses_the_live_campaign_price(self):
        deal = make_product('Deal', self.brand, '1000.00')
        make_product('Plain', self.brand, '700.00')
        make_live([deal], value='20')

        response = self.get()

        self.assertEqual(D(str(response.data['min_price'])), D('700.00'))
        self.assertEqual(D(str(response.data['max_price'])), D('800.00'))

    def test_unknown_inactive_and_deleted_brand_return_404(self):
        inactive = Brand.objects.create(
            name='Dormant', slug='dormant', is_active=False,
        )
        deleted = Brand.objects.create(name='Deleted', slug='deleted')
        Brand.objects.filter(pk=deleted.pk).update(
            deleted_at=timezone.now(),
        )

        self.assertEqual(
            self.client.get(f'{BRANDS}999999/price-range/').status_code, 404)
        self.assertEqual(self.get(inactive).status_code, 404)
        self.assertEqual(self.get(deleted).status_code, 404)

    def test_matches_the_category_price_range_for_the_same_products(self):
        category = make_category('Cat')
        make_product('A', self.brand, '700.00', [category])
        make_product('B', self.brand, '1500.00', [category],
                     discount_type='FLAT', discount_value=D('100'))

        brand_range = self.get().data
        category_range = self.client.get(
            f'/api/v1/categories/{category.id}/price-range/').data

        self.assertEqual(brand_range['min_price'],
                         category_range['min_price'])
        self.assertEqual(brand_range['max_price'],
                         category_range['max_price'])


class BrandCategoriesTests(APITestCase):
    def setUp(self):
        self.brand = Brand.objects.create(name='Acme', slug='acme')
        self.other = Brand.objects.create(name='Other', slug='other')
        self.root = make_category('Computers')
        self.mid = make_category('Laptops', self.root)
        self.leaf = make_category('Gaming', self.mid)
        self.sibling = make_category('Office', self.mid)
        self.unrelated = make_category('Phones')

    def get(self, brand=None):
        brand = brand or self.brand
        return self.client.get(f'{BRANDS}{brand.id}/categories/')

    def ids(self, response):
        return [row['id'] for row in response.data]

    def test_direct_categories_plus_ancestors_without_duplicates(self):
        make_product('A', self.brand, categories=[self.leaf])
        make_product('B', self.brand, categories=[self.leaf, self.mid])
        make_product('X', self.other, categories=[self.unrelated])

        response = self.get()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            sorted(self.ids(response)),
            sorted([self.root.id, self.mid.id, self.leaf.id]),
        )
        self.assertEqual(len(set(self.ids(response))), len(response.data))

    def test_row_shape_and_by_slug(self):
        make_product('A', self.brand, categories=[self.mid])

        response = self.client.get(f'{BRANDS}acme/categories/')

        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data, list)
        rows = {row['id']: row for row in response.data}
        self.assertEqual(rows[self.mid.id], {
            'id': self.mid.id, 'name': 'Laptops', 'slug': 'laptops',
            'parent': self.root.id,
        })
        self.assertIsNone(rows[self.root.id]['parent'])

    def test_ordered_like_the_category_list(self):
        make_product('A', self.brand,
                     categories=[self.sibling, self.leaf])
        Category.objects.filter(pk=self.sibling.pk).update(display_order=0)
        Category.objects.filter(pk=self.leaf.pk).update(display_order=5)

        response = self.get()
        expected = list(
            Category.objects.filter(id__in=self.ids(response))
            .values_list('id', flat=True)
        )

        self.assertEqual(self.ids(response), expected)

    def test_inactive_and_deleted_products_do_not_count(self):
        make_product('Off', self.brand, categories=[self.leaf],
                     is_active=False)
        gone = make_product('Gone', self.brand, categories=[self.sibling])
        Product.objects.filter(pk=gone.pk).update(
            deleted_at=timezone.now(),
        )

        self.assertEqual(self.get().data, [])

    def test_inactive_and_deleted_categories_are_left_out(self):
        make_product('A', self.brand,
                     categories=[self.leaf, self.sibling])
        Category.objects.filter(pk=self.leaf.pk).update(is_active=False)
        Category.objects.filter(pk=self.sibling.pk).update(
            deleted_at=timezone.now(),
        )

        response = self.get()

        self.assertEqual(self.ids(response), [])

    def test_every_listed_category_filters_to_a_non_empty_product_list(self):
        make_product('A', self.brand, categories=[self.leaf])

        for category_id in self.ids(self.get()):
            listing = self.client.get(
                f'/api/v1/products/?brands={self.brand.id}'
                f'&categories={category_id}')
            self.assertEqual(listing.data['count'], 1, category_id)

    def test_empty_brand_unknown_and_inactive_brand(self):
        inactive = Brand.objects.create(
            name='Dormant', slug='dormant', is_active=False,
        )

        self.assertEqual(self.get().data, [])
        self.assertEqual(
            self.client.get(f'{BRANDS}999999/categories/').status_code, 404)
        self.assertEqual(self.get(inactive).status_code, 404)

    def test_query_count_does_not_grow_with_categories(self):
        make_product('A', self.brand, categories=[self.leaf])
        with CaptureQueriesContext(connection) as few:
            self.get()
        for index in range(5):
            make_product(
                f'P{index}', self.brand,
                categories=[make_category(f'Extra {index}', self.mid)],
            )
        with CaptureQueriesContext(connection) as many:
            self.get()

        self.assertEqual(len(few), len(many))


class BrandAttributeFacetsTests(APITestCase):
    def test_facets_are_scoped_by_brands(self):
        acme = Brand.objects.create(name='Acme', slug='acme')
        other = Brand.objects.create(name='Other', slug='other')
        attribute = Attribute.objects.create(name='Capacity')
        gb16 = AttributeValue.objects.create(attribute=attribute,
                                             value='16GB')
        gb32 = AttributeValue.objects.create(attribute=attribute,
                                             value='32GB')
        for brand, value in ((acme, gb16), (other, gb32)):
            product = make_product(f'{brand.name} item', brand)
            ProductAttributeValue.objects.create(
                product=product, value=value)

        response = self.client.get(
            f'/api/v1/products/attribute-facets/?brands={acme.id}')

        self.assertEqual(response.status_code, 200)
        values = {
            value['slug']: value['count']
            for facet in response.data for value in facet['values']
        }
        self.assertEqual(values, {gb16.slug: 1})
