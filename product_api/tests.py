import os
import tempfile
from decimal import Decimal
from io import BytesIO, StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import connection
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.test.utils import CaptureQueriesContext
from PIL import Image as PilImage
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.test import APIClient

from EcommerceBackend.core.choices import ModerationStatus
from category_api.models import Category
from customer_api.models import CustomerProfile
from inventory_api.models import InventoryMovement, MovementType
from product_api.models import (
    Attribute,
    AttributeValue,
    Brand,
    Product,
    ProductAttributeValue,
    ProductImage,
    ProductPriceHistory,
    ProductVariant,
)
from review_api.models import Review
from sale_api.models import Sale, SaleItem, SaleStatus
from product_api.services import (
    get_product_categories,
    get_product_image_optimize_run,
    get_product_image_recalc_run,
    record_product_image_recalc_batch,
    reorder_product_images,
    replace_product_image,
    set_product_image_default,
    soft_delete_product_image,
    start_product_image_optimize_run,
    start_product_image_recalc_run,
    upload_product_image,
    delete_attribute,
    get_or_create_attribute_value,
)
from product_api.services.attribute_import import (
    extract_short_description_pairs,
    skip_reason,
)
from product_api.tasks import (
    optimize_product_image_task,
    recalculate_product_image_resolution_task,
)


class ProductVariantApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='tester@example.com',
            username='tester',
            password='secret123'
        )
        self.client.force_authenticate(user=self.user)
        self.user.user_permissions.add(
            Permission.objects.get(codename='add_productvariant'),
            Permission.objects.get(codename='view_productvariant'),
        )
        self.product = Product.objects.create(
            name='Sample Product',
            current_selling_price='10.00',
            slug='sample-product'
        )

    def test_create_variant_allows_null_name(self):
        response = self.client.post(
            '/api/v1/product-variants/',
            {
                'product': self.product.id,
                'sku': 'SKU-001',
                'name': None,
            },
            format='json'
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(response.data['name'])
        self.assertTrue(
            ProductVariant.objects.filter(pk=response.data['id']).exists()
        )
        self.assertIsNone(
            ProductVariant.objects.get(pk=response.data['id']).name
        )

    def test_list_product_variants_by_product(self):
        ProductVariant.objects.create(
            product=self.product,
            sku='SKU-001',
            name='Blue Variant'
        )
        ProductVariant.objects.create(
            product=self.product,
            sku='SKU-002',
            name='Red Variant'
        )

        response = self.client.get(
            f'/api/v1/products/{self.product.id}/product-variants/'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(len(response.data['results']), 2)

    def test_list_variants_endpoint_works(self):
        ProductVariant.objects.create(
            product=self.product,
            sku='SKU-001',
            name='Blue Variant'
        )

        response = self.client.get('/api/v1/product-variants/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['sku'], 'SKU-001')

    def test_list_products_filters_by_multiple_categories(self):
        category_one = Category.objects.create(name='Category One', slug='category-one')
        category_two = Category.objects.create(name='Category Two', slug='category-two')
        category_three = Category.objects.create(name='Category Three', slug='category-three')

        matching_product = Product.objects.create(
            name='Filtered Product',
            current_selling_price='15.00',
            slug='filtered-product'
        )
        matching_product.categories.add(category_one, category_two)

        other_product = Product.objects.create(
            name='Other Product',
            current_selling_price='20.00',
            slug='other-product'
        )
        other_product.categories.add(category_three)

        response = self.client.get(
            f'/api/v1/products/?categories={category_one.id}&categories={category_two.id}'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['name'], 'Filtered Product')


class ProductWriteAuthorizationTests(TestCase):
    """A plain authenticated customer cannot write catalog data."""

    def setUp(self):
        self.client = APIClient()
        self.customer = get_user_model().objects.create_user(
            email='shopper@example.com',
            username='shopper',
            password='secret123',
        )
        self.product = Product.objects.create(
            name='Locked Product',
            current_selling_price='10.00',
            slug='locked-product',
        )

    def test_customer_cannot_create_or_write_a_product(self):
        self.client.force_authenticate(user=self.customer)

        self.assertEqual(
            self.client.post(
                '/api/v1/products/',
                {'name': 'New', 'current_selling_price': '5.00'},
                format='json',
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                f'/api/v1/products/{self.product.id}/',
                {'name': 'Renamed'},
                format='json',
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.delete(
                f'/api/v1/products/{self.product.id}/',
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get('/api/v1/products/').status_code,
            status.HTTP_200_OK,
        )

    def test_customer_cannot_create_a_product_variant(self):
        self.client.force_authenticate(user=self.customer)

        self.assertEqual(
            self.client.post(
                '/api/v1/product-variants/',
                {'product': self.product.id, 'sku': 'SKU-LOCKED'},
                format='json',
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get('/api/v1/product-variants/').status_code,
            status.HTTP_403_FORBIDDEN,
        )


class ProductIsZeroFilterTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='zero-tester@example.com',
            username='zero-tester',
            password='secret123'
        )
        self.client.force_authenticate(user=self.user)
        self.zero_product = Product.objects.create(
            name='Zero Priced Product',
            current_selling_price='0.00',
            slug='zero-priced-product'
        )
        self.paid_product = Product.objects.create(
            name='Paid Product',
            current_selling_price='25.00',
            slug='paid-product'
        )

    def test_is_zero_true_returns_only_zero_priced_products(self):
        response = self.client.get('/api/v1/products/?is_zero=true')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(
            response.data['results'][0]['name'],
            'Zero Priced Product'
        )

    def test_is_zero_false_excludes_zero_priced_products(self):
        response = self.client.get('/api/v1/products/?is_zero=false')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['name'], 'Paid Product')

    def test_is_zero_absent_returns_all_products(self):
        response = self.client.get('/api/v1/products/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)


class ProductIsOutOfStockFilterTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='stock-tester@example.com',
            username='stock-tester',
            password='secret123'
        )
        self.client.force_authenticate(user=self.user)
        self.out_of_stock_product = Product.objects.create(
            name='Out Of Stock Product',
            current_selling_price='25.00',
            slug='out-of-stock-product',
            is_out_of_stock=True,
        )
        self.in_stock_product = Product.objects.create(
            name='In Stock Product',
            current_selling_price='25.00',
            slug='in-stock-product',
        )

    def test_is_out_of_stock_true_returns_only_flagged_products(self):
        response = self.client.get(
            '/api/v1/products/?is_out_of_stock=true'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(
            response.data['results'][0]['name'],
            'Out Of Stock Product',
        )

    def test_is_out_of_stock_false_excludes_flagged_products(self):
        response = self.client.get(
            '/api/v1/products/?is_out_of_stock=false'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(
            response.data['results'][0]['name'], 'In Stock Product'
        )

    def test_is_out_of_stock_absent_returns_all_products(self):
        response = self.client.get('/api/v1/products/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)


class ProductCategoryDescendantFilterTests(TestCase):
    """
    A category's products are its own plus every descendant category's
    (issue #905), so a product tagged only to a subcategory still shows
    up when browsing any of its ancestors.
    """

    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='category-filter-tester@example.com',
            username='category-filter-tester',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)

        self.root = Category.objects.create(name='Components', slug='components')
        self.parent = Category.objects.create(
            name='Processors', slug='processors', parent=self.root,
        )
        self.leaf = Category.objects.create(
            name='AMD Processors', slug='amd-processors', parent=self.parent,
        )
        self.sibling = Category.objects.create(
            name='Intel Processors', slug='intel-processors', parent=self.parent,
        )

        self.leaf_product = Product.objects.create(
            name='Ryzen 7', slug='ryzen-7', current_selling_price='250.00',
        )
        self.leaf_product.categories.set([self.leaf])

        self.chain_product = Product.objects.create(
            name='Ryzen 9', slug='ryzen-9', current_selling_price='450.00',
        )
        self.chain_product.categories.set(
            [self.leaf, self.parent, self.root]
        )

        self.sibling_product = Product.objects.create(
            name='Core i7', slug='core-i7', current_selling_price='300.00',
        )
        self.sibling_product.categories.set([self.sibling])

    def _names(self, response):
        return {item['name'] for item in response.data['results']}

    def test_leaf_tagged_product_shows_under_every_ancestor(self):
        for category in (self.leaf, self.parent, self.root):
            response = self.client.get(
                f'/api/v1/products/?categories={category.id}'
            )
            self.assertIn(
                'Ryzen 7', self._names(response),
                f'Ryzen 7 missing under {category.name}',
            )

    def test_leaf_tagged_product_does_not_show_under_sibling(self):
        response = self.client.get(
            f'/api/v1/products/?categories={self.sibling.id}'
        )

        self.assertNotIn('Ryzen 7', self._names(response))
        self.assertIn('Core i7', self._names(response))

    def test_product_tagged_to_the_whole_chain_appears_once(self):
        response = self.client.get(
            f'/api/v1/products/?categories={self.root.id}'
        )

        names = [item['name'] for item in response.data['results']]
        self.assertEqual(names.count('Ryzen 9'), 1)
        # Every product in the tree: Ryzen 7, Ryzen 9 and Core i7.
        self.assertEqual(response.data['count'], 3)

    def test_overlapping_category_ids_return_no_duplicates(self):
        response = self.client.get(
            f'/api/v1/products/?categories={self.leaf.id},{self.parent.id},{self.root.id}'  # noqa: E501
        )

        names = [item['name'] for item in response.data['results']]
        self.assertEqual(names.count('Ryzen 9'), 1)
        self.assertEqual(response.data['count'], 3)

    def test_review_aggregates_are_not_inflated_by_the_category_expansion(self):
        reviewers = [
            get_user_model().objects.create_user(
                email=f'reviewer-{i}@example.com',
                username=f'reviewer-{i}',
                password='secret123',
            )
            for i in range(2)
        ]
        for reviewer, rating in zip(reviewers, (4, 5)):
            Review.objects.create(
                product=self.chain_product,
                created_by=reviewer,
                updated_by=reviewer,
                rating=rating,
                title='Title',
                body='Body',
                status=ModerationStatus.APPROVED,
            )

        response = self.client.get(
            f'/api/v1/products/?categories={self.root.id}'
        )

        result = next(
            item for item in response.data['results']
            if item['name'] == 'Ryzen 9'
        )
        self.assertEqual(result['total_reviews'], 2)
        self.assertEqual(result['average_rating'], 4.5)

    def test_unknown_category_id_returns_no_products(self):
        response = self.client.get('/api/v1/products/?categories=999999')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 0)

    def test_soft_deleted_subcategory_is_not_expanded_into(self):
        self.leaf.soft_delete()

        response = self.client.get(
            f'/api/v1/products/?categories={self.parent.id}'
        )

        self.assertNotIn('Ryzen 7', self._names(response))


class ProductBrandFilterTests(TestCase):
    """
    ``brands`` filters by real brand id and, via the ``0`` sentinel,
    by "no brand assigned" (issue #911), combinable in one call.
    """

    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='brand-filter-tester@example.com',
            username='brand-filter-tester',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)

        self.apple = Brand.objects.create(name='Apple', slug='apple')
        self.msi = Brand.objects.create(name='MSI', slug='msi')

        self.apple_product = Product.objects.create(
            name='iPhone', slug='iphone', current_selling_price='999.00',
            brand=self.apple,
        )
        self.msi_product = Product.objects.create(
            name='Raider', slug='raider', current_selling_price='1999.00',
            brand=self.msi,
        )
        self.unbranded_product = Product.objects.create(
            name='Generic Cable', slug='generic-cable',
            current_selling_price='5.00',
        )

    def _names(self, response):
        return {item['name'] for item in response.data['results']}

    def test_filters_by_a_single_brand_id(self):
        response = self.client.get(
            f'/api/v1/products/?brands={self.apple.id}'
        )
        self.assertEqual(self._names(response), {'iPhone'})

    def test_filters_by_multiple_brand_ids(self):
        response = self.client.get(
            f'/api/v1/products/?brands={self.apple.id},{self.msi.id}'
        )
        self.assertEqual(self._names(response), {'iPhone', 'Raider'})

    def test_sentinel_zero_matches_only_unbranded_products(self):
        response = self.client.get('/api/v1/products/?brands=0')
        self.assertEqual(self._names(response), {'Generic Cable'})

    def test_sentinel_zero_combines_with_real_brand_ids(self):
        response = self.client.get(
            f'/api/v1/products/?brands=0,{self.apple.id}'
        )
        self.assertEqual(self._names(response), {'iPhone', 'Generic Cable'})

    def test_empty_brands_value_returns_every_product(self):
        response = self.client.get('/api/v1/products/?brands=')
        self.assertEqual(
            self._names(response),
            {'iPhone', 'Raider', 'Generic Cable'},
        )


class BrandProductCountTests(TestCase):
    """Brand list exposes an active, non-deleted product_count (issue #911)."""

    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='brand-count-tester@example.com',
            username='brand-count-tester',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)

        self.apple = Brand.objects.create(name='Apple', slug='apple')
        self.empty_brand = Brand.objects.create(name='Acer', slug='acer')

        self.active_product = Product.objects.create(
            name='iPhone', slug='iphone', current_selling_price='999.00',
            brand=self.apple,
        )
        self.inactive_product = Product.objects.create(
            name='Old iPhone', slug='old-iphone',
            current_selling_price='499.00', brand=self.apple,
        )
        self.inactive_product.soft_delete()

    def _counts_by_name(self, response):
        return {
            item['name']: item['product_count']
            for item in response.data['results']
        }

    def test_count_includes_only_active_products(self):
        response = self.client.get('/api/v1/brands/')
        counts = self._counts_by_name(response)

        self.assertEqual(counts['Apple'], 1)
        self.assertEqual(counts['Acer'], 0)

    def test_retrieve_action_does_not_require_the_annotation(self):
        response = self.client.get(f'/api/v1/brands/{self.apple.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('product_count', response.data)


class BrandReorderTests(TestCase):
    """POST /api/v1/brands/reorder/ saves one order atomically (#973)."""

    URL = '/api/v1/brands/reorder/'

    def setUp(self):
        User = get_user_model()
        self.client = APIClient()
        self.staff = User.objects.create_user(
            email='brand-reorder-staff@example.com',
            username='brand-reorder-staff', password='secret123',
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='change_brand')
        )
        self.customer = User.objects.create_user(
            email='brand-reorder-customer@example.com',
            username='brand-reorder-customer', password='secret123',
        )
        self.brands = [
            Brand.objects.create(
                name=f'Brand {n}', slug=f'brand-{n}', display_order=n,
            )
            for n in range(1, 6)
        ]
        self.ids = [b.id for b in self.brands]
        self.client.force_authenticate(user=self.staff)

    def _post(self, ids):
        return self.client.post(self.URL, {'brand_ids': ids}, format='json')

    def _order(self):
        return list(
            Brand.objects.order_by('display_order', 'id')
            .values_list('id', 'display_order')
        )

    def test_full_reorder_is_saved_and_compact(self):
        new = list(reversed(self.ids))
        response = self._post(new)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [(i['id'], i['display_order']) for i in response.data],
            list(zip(new, range(1, 6))),
        )
        self.assertEqual(self._order(), list(zip(new, range(1, 6))))

    def test_subset_takes_its_own_positions_others_stay(self):
        a, b, c, d, e = self.ids
        # Swap the brands at positions 2 and 4 only.
        response = self._post([d, b])
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [i for i, _ in self._order()], [a, d, c, b, e],
        )

    def test_duplicate_and_gapped_orders_are_repaired(self):
        a, b, c, d, e = self.ids
        Brand.objects.filter(pk__in=[a, b, c]).update(display_order=1)
        Brand.objects.filter(pk=d).update(display_order=7)
        Brand.objects.filter(pk=e).update(display_order=9)
        # Current order by (display_order, id): a, b, c, d, e.
        response = self._post([c, a])
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            self._order(), list(zip([c, b, a, d, e], range(1, 6))),
        )

    def test_unchanged_order_writes_nothing(self):
        before = list(
            Brand.objects.order_by('id').values_list('id', 'updated_at')
        )
        self.assertEqual(self._post(self.ids).status_code, 200)
        after = list(
            Brand.objects.order_by('id').values_list('id', 'updated_at')
        )
        self.assertEqual(before, after)

    def test_unknown_inactive_or_deleted_brand_rejects_whole_request(self):
        a, b, c, d, e = self.ids
        Brand.objects.get(pk=c).soft_delete()
        for bad in ([a, c], [a, 999999]):
            with self.subTest(bad=bad):
                response = self._post(bad + [b])
                self.assertEqual(response.status_code, 400)
        self.assertEqual(
            [i for i, _ in self._order() if i != c], [a, b, d, e],
        )

    def test_duplicate_ids_and_bad_bodies_are_rejected(self):
        a, b = self.ids[:2]
        self.assertEqual(self._post([a, a]).status_code, 400)
        self.assertEqual(self._post([]).status_code, 400)
        self.assertEqual(self._post(['x']).status_code, 400)
        self.assertEqual(
            self.client.post(self.URL, {}, format='json').status_code, 400,
        )

    def test_needs_change_brand_permission(self):
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(self._post(self.ids).status_code, 403)
        self.client.force_authenticate(user=None)
        self.assertEqual(self._post(self.ids).status_code, 401)
        self.assertEqual(
            [i for i, _ in self._order()], self.ids,
        )

    def test_brand_detail_route_still_works(self):
        response = self.client.get(f'/api/v1/brands/{self.ids[0]}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class BrandWritePermissionTests(TestCase):
    """Brand writes need add/change/delete_brand; reads stay public (#975)."""

    def setUp(self):
        User = get_user_model()
        self.client = APIClient()
        self.customer = User.objects.create_user(
            email='brand-perm-customer@example.com',
            username='brand-perm-customer', password='secret123',
        )
        self.staff = User.objects.create_user(
            email='brand-perm-staff@example.com',
            username='brand-perm-staff', password='secret123',
        )
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=['add_brand', 'change_brand', 'delete_brand'],
        ))
        self.brand = Brand.objects.create(
            name='Acme', slug='acme', display_order=1,
        )

    def _writes(self):
        return [
            self.client.post('/api/v1/brands/', {'name': 'New'}),
            self.client.patch(
                f'/api/v1/brands/{self.brand.id}/', {'name': 'Renamed'},
            ),
            self.client.delete(f'/api/v1/brands/{self.brand.id}/'),
        ]

    def test_customer_cannot_write_brands(self):
        self.client.force_authenticate(user=self.customer)
        for response in self._writes():
            self.assertEqual(response.status_code, 403)
        self.brand.refresh_from_db()
        self.assertEqual(self.brand.name, 'Acme')
        self.assertTrue(self.brand.is_active)
        self.assertFalse(Brand.objects.filter(name='New').exists())

    def test_anonymous_cannot_write_brands(self):
        for response in self._writes():
            self.assertEqual(response.status_code, 401)

    def test_each_write_needs_its_own_permission(self):
        for codename, index in (
            ('add_brand', 0), ('change_brand', 1), ('delete_brand', 2),
        ):
            with self.subTest(codename=codename):
                user = get_user_model().objects.create_user(
                    email=f'only-{codename}@example.com',
                    username=f'only-{codename}', password='secret123',
                )
                user.user_permissions.add(
                    Permission.objects.get(codename=codename)
                )
                self.client.force_authenticate(user=user)
                statuses = [r.status_code for r in self._writes()]
                self.assertNotEqual(statuses[index], 403)
                self.assertEqual(
                    [s for i, s in enumerate(statuses) if i != index],
                    [403, 403],
                )
                Brand.objects.filter(pk=self.brand.pk).update(
                    is_active=True, deleted_at=None, name='Acme',
                )
                Brand.objects.filter(name='New').delete()

    def test_staff_with_permissions_can_write(self):
        self.client.force_authenticate(user=self.staff)
        created = self.client.post('/api/v1/brands/', {'name': 'New'})
        self.assertEqual(created.status_code, 201)
        changed = self.client.patch(
            f'/api/v1/brands/{self.brand.id}/', {'name': 'Renamed'},
        )
        self.assertEqual(changed.status_code, 200)
        deleted = self.client.delete(f'/api/v1/brands/{self.brand.id}/')
        self.assertEqual(deleted.status_code, 204)

    def test_reads_stay_public(self):
        for url in (
            '/api/v1/brands/',
            f'/api/v1/brands/{self.brand.id}/',
            f'/api/v1/brands/{self.brand.id}/price-range/',
            f'/api/v1/brands/{self.brand.id}/categories/',
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


class BrandDeleteOrderTests(TestCase):
    """Deleting a brand closes the gap in display_order (#977)."""

    def setUp(self):
        self.client = APIClient()
        self.staff = get_user_model().objects.create_user(
            email='brand-delete-staff@example.com',
            username='brand-delete-staff', password='secret123',
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='delete_brand')
        )
        self.client.force_authenticate(user=self.staff)
        self.brands = [
            Brand.objects.create(
                name=f'Brand {n}', slug=f'brand-{n}', display_order=n,
            )
            for n in range(1, 6)
        ]

    def _order(self):
        return list(
            Brand.objects.filter(is_active=True)
            .order_by('display_order', 'id')
            .values_list('name', 'display_order')
        )

    def _delete(self, brand):
        return self.client.delete(f'/api/v1/brands/{brand.id}/')

    def test_deleting_a_middle_brand_closes_the_gap(self):
        self.assertEqual(self._delete(self.brands[2]).status_code, 204)
        self.assertEqual(
            self._order(),
            [('Brand 1', 1), ('Brand 2', 2), ('Brand 4', 3),
             ('Brand 5', 4)],
        )

    def test_deleting_first_and_last_keeps_numbers_continuous(self):
        self._delete(self.brands[0])
        self._delete(self.brands[4])
        self.assertEqual(
            self._order(),
            [('Brand 2', 1), ('Brand 3', 2), ('Brand 4', 3)],
        )

    def test_existing_gaps_and_duplicates_are_repaired(self):
        Brand.objects.filter(pk=self.brands[1].pk).update(display_order=1)
        Brand.objects.filter(pk=self.brands[3].pk).update(display_order=9)
        self._delete(self.brands[4])
        self.assertEqual(
            self._order(),
            [('Brand 1', 1), ('Brand 2', 2), ('Brand 3', 3),
             ('Brand 4', 4)],
        )

    def test_products_keep_existing_but_lose_the_brand(self):
        product = Product.objects.create(
            name='Phone', slug='phone', current_selling_price='10.00',
            brand=self.brands[0],
        )
        self._delete(self.brands[0])
        product.refresh_from_db()
        self.assertIsNone(product.brand)

    def test_failed_delete_changes_nothing(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self._delete(self.brands[2]).status_code, 401)
        self.assertEqual(
            [o for _, o in self._order()], [1, 2, 3, 4, 5],
        )


class BrandActiveTests(TestCase):
    """Activate, deactivate, include_inactive and summary (#979)."""

    def setUp(self):
        User = get_user_model()
        self.client = APIClient()
        self.staff = User.objects.create_user(
            email='brand-active-staff@example.com',
            username='brand-active-staff', password='secret123',
        )
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=['view_brand', 'change_brand', 'delete_brand'],
        ))
        self.customer = User.objects.create_user(
            email='brand-active-customer@example.com',
            username='brand-active-customer', password='secret123',
        )
        self.brands = [
            Brand.objects.create(
                name=f'Brand {n}', slug=f'brand-{n}', display_order=n,
            )
            for n in range(1, 5)
        ]
        self.client.force_authenticate(user=self.staff)

    def _active_order(self):
        return list(
            Brand.objects.filter(is_active=True)
            .order_by('display_order', 'id')
            .values_list('name', 'display_order')
        )

    def _post(self, brand, action):
        return self.client.post(f'/api/v1/brands/{brand.id}/{action}/')

    def test_deactivate_hides_the_brand_and_closes_the_gap(self):
        response = self._post(self.brands[1], 'deactivate')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['is_active'])
        self.assertEqual(
            self._active_order(),
            [('Brand 1', 1), ('Brand 3', 2), ('Brand 4', 3)],
        )

    def test_activate_places_the_brand_last(self):
        self._post(self.brands[0], 'deactivate')
        response = self._post(self.brands[0], 'activate')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['is_active'])
        self.assertEqual(
            self._active_order(),
            [('Brand 2', 1), ('Brand 3', 2), ('Brand 4', 3),
             ('Brand 1', 4)],
        )

    def test_repeating_an_action_changes_nothing(self):
        self._post(self.brands[1], 'deactivate')
        before = self._active_order()
        self.assertEqual(self._post(self.brands[1], 'deactivate').status_code,
                         200)
        self.assertEqual(self._active_order(), before)

    def test_inactive_brand_is_hidden_from_every_public_reader(self):
        self._post(self.brands[1], 'deactivate')
        inactive = self.brands[1]
        self.client.force_authenticate(user=None)
        names = [
            b['name'] for b in
            self.client.get('/api/v1/brands/').data['results']
        ]
        self.assertNotIn('Brand 2', names)
        for suffix in ('', 'price-range/', 'categories/'):
            with self.subTest(suffix=suffix):
                self.assertEqual(
                    self.client.get(
                        f'/api/v1/brands/{inactive.id}/{suffix}'
                    ).status_code,
                    404,
                )
        # include_inactive is ignored without view_brand.
        for user in (None, self.customer):
            self.client.force_authenticate(user=user)
            response = self.client.get(
                '/api/v1/brands/?include_inactive=true'
            )
            self.assertEqual(response.data['count'], 3)

    def test_include_inactive_with_view_brand(self):
        self._post(self.brands[1], 'deactivate')
        response = self.client.get('/api/v1/brands/?include_inactive=true')
        self.assertEqual(response.data['count'], 4)
        response = self.client.get(
            '/api/v1/brands/?include_inactive=true&is_active=false'
        )
        self.assertEqual(
            [b['name'] for b in response.data['results']], ['Brand 2'],
        )
        self.assertEqual(
            self.client.get(
                f'/api/v1/brands/{self.brands[1].id}/?include_inactive=true'
            ).status_code,
            200,
        )
        # Default stays active only, even for staff.
        self.assertEqual(self.client.get('/api/v1/brands/').data['count'], 3)

    def test_inactive_brand_can_be_edited_and_deleted(self):
        brand = self.brands[1]
        self._post(brand, 'deactivate')
        before = self._active_order()
        patched = self.client.patch(
            f'/api/v1/brands/{brand.id}/',
            {'description': 'x', 'display_order': 1},
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(self._active_order(), before)
        self.assertEqual(
            self.client.delete(f'/api/v1/brands/{brand.id}/').status_code,
            204,
        )

    def test_is_active_cannot_be_set_through_update(self):
        self.client.patch(
            f'/api/v1/brands/{self.brands[0].id}/', {'is_active': 'false'},
        )
        self.brands[0].refresh_from_db()
        self.assertTrue(self.brands[0].is_active)

    def test_summary_counts(self):
        self._post(self.brands[1], 'deactivate')
        response = self.client.get('/api/v1/brands/summary/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            dict(response.data),
            {'total': 4, 'active': 3, 'inactive': 1,
             'with_products': 0, 'without_products': 4},
        )

    def test_permissions(self):
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(self._post(self.brands[0], 'deactivate').status_code,
                         403)
        self.assertEqual(self._post(self.brands[0], 'activate').status_code,
                         403)
        self.assertEqual(
            self.client.get('/api/v1/brands/summary/').status_code, 403,
        )
        self.client.force_authenticate(user=None)
        self.assertEqual(self._post(self.brands[0], 'deactivate').status_code,
                         401)
        self.assertEqual(
            self.client.get('/api/v1/brands/summary/').status_code, 401,
        )
        self.brands[0].refresh_from_db()
        self.assertTrue(self.brands[0].is_active)


class BrandNoProductFilterTests(TestCase):
    """`no_product` on the brand list matches product_count == 0 (#981)."""

    def setUp(self):
        self.client = APIClient()
        self.staff = get_user_model().objects.create_user(
            email='brand-noproduct-staff@example.com',
            username='brand-noproduct-staff', password='secret123',
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_brand')
        )
        self.client.force_authenticate(user=self.staff)
        self.full = Brand.objects.create(name='Full', slug='full')
        self.empty = Brand.objects.create(name='Empty', slug='empty')
        self.only_deleted = Brand.objects.create(name='Gone', slug='gone')
        self.inactive_only = Brand.objects.create(name='Off', slug='off')
        self.paused = Brand.objects.create(name='Paused', slug='paused')
        self.paused.is_active = False
        self.paused.save()
        Product.objects.create(
            name='P1', slug='p1', current_selling_price='1.00',
            brand=self.full,
        )
        Product.objects.create(
            name='P2', slug='p2', current_selling_price='1.00',
            brand=self.full,
        )
        deleted = Product.objects.create(
            name='P3', slug='p3', current_selling_price='1.00',
            brand=self.only_deleted,
        )
        deleted.soft_delete()
        off = Product.objects.create(
            name='P4', slug='p4', current_selling_price='1.00',
            brand=self.inactive_only,
        )
        off.is_active = False
        off.save()

    def _names(self, query):
        response = self.client.get(f'/api/v1/brands/?{query}')
        self.assertEqual(response.status_code, 200)
        return sorted(b['name'] for b in response.data['results'])

    def test_true_keeps_brands_without_an_active_product(self):
        self.assertEqual(
            self._names('no_product=true'), ['Empty', 'Gone', 'Off'],
        )

    def test_false_keeps_brands_with_a_product(self):
        self.assertEqual(self._names('no_product=false'), ['Full'])

    def test_matches_the_product_count_shown_in_the_list(self):
        response = self.client.get('/api/v1/brands/?no_product=true')
        self.assertEqual(
            {b['product_count'] for b in response.data['results']}, {0},
        )

    def test_rows_are_not_duplicated_by_several_products(self):
        response = self.client.get('/api/v1/brands/?no_product=false')
        self.assertEqual(response.data['count'], 1)

    def test_combines_with_inactive_and_search(self):
        self.assertEqual(
            self._names('include_inactive=true&no_product=true'),
            ['Empty', 'Gone', 'Off', 'Paused'],
        )
        self.assertEqual(
            self._names(
                'include_inactive=true&no_product=true&is_active=false'
            ),
            ['Paused'],
        )
        self.assertEqual(
            self._names('no_product=true&search=emp'), ['Empty'],
        )

    def test_omitted_returns_every_active_brand(self):
        self.assertEqual(
            self._names(''), ['Empty', 'Full', 'Gone', 'Off'],
        )


class BrandSummaryProductCountsTests(BrandNoProductFilterTests):
    """`with_products` / `without_products` match the filter (#983)."""

    def test_counts_split_every_brand_once(self):
        response = self.client.get('/api/v1/brands/summary/')
        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual(data['total'], 5)
        self.assertEqual(data['with_products'], 1)
        self.assertEqual(data['without_products'], 4)
        self.assertEqual(
            data['with_products'] + data['without_products'], data['total'],
        )

    def test_without_products_equals_the_filtered_list(self):
        summary = self.client.get('/api/v1/brands/summary/').data
        listed = self.client.get(
            '/api/v1/brands/?include_inactive=true&no_product=true'
        ).data
        self.assertEqual(summary['without_products'], listed['count'])
        listed = self.client.get(
            '/api/v1/brands/?include_inactive=true&no_product=false'
        ).data
        self.assertEqual(summary['with_products'], listed['count'])


class ProductIsZeroUpcomingPriceTests(TestCase):
    """The is_zero filter must not reveal a hidden upcoming price."""

    def setUp(self):
        User = get_user_model()
        self.client = APIClient()
        self.customer = User.objects.create_user(
            email='zero-customer@example.com', username='zero-customer',
            password='secret123',
        )
        self.staff = User.objects.create_user(
            email='zero-staff@example.com', username='zero-staff',
            password='secret123', is_staff=True,
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='change_product')
        )
        self.upcoming_zero = Product.objects.create(
            name='Upcoming Zero', current_selling_price='0.00',
            slug='upcoming-zero', is_upcoming=True,
        )
        self.upcoming_paid = Product.objects.create(
            name='Upcoming Paid', current_selling_price='9.00',
            slug='upcoming-paid', is_upcoming=True,
        )
        self.released_zero = Product.objects.create(
            name='Released Zero', current_selling_price='0.00',
            slug='released-zero',
        )

    def _slugs(self, query):
        response = self.client.get(f'/api/v1/products/?{query}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {row['slug'] for row in response.data['results']}

    def test_customer_cannot_probe_upcoming_price_with_is_zero(self):
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(
            self._slugs('is_upcoming=true&is_zero=true'), set()
        )
        # Both upcoming products stay listed whatever the price.
        self.assertEqual(
            self._slugs('is_upcoming=true&is_zero=false'),
            {'upcoming-zero', 'upcoming-paid'},
        )
        self.assertEqual(
            self._slugs('is_zero=true'), {'released-zero'}
        )

    def test_anonymous_cannot_probe_upcoming_price_with_is_zero(self):
        self.assertEqual(
            self._slugs('is_upcoming=true&is_zero=true'), set()
        )

    def test_staff_who_can_set_prices_keep_the_true_filter(self):
        self.client.force_authenticate(user=self.staff)
        self.assertEqual(
            self._slugs('is_upcoming=true&is_zero=true'),
            {'upcoming-zero'},
        )


class ProductIsUpcomingFilterTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='upcoming-tester@example.com',
            username='upcoming-tester',
            password='secret123'
        )
        self.client.force_authenticate(user=self.user)
        self.upcoming_product = Product.objects.create(
            name='Upcoming Product',
            current_selling_price='25.00',
            slug='upcoming-product',
            is_upcoming=True,
        )
        self.released_product = Product.objects.create(
            name='Released Product',
            current_selling_price='25.00',
            slug='released-product',
        )

    def test_is_upcoming_true_returns_only_flagged_products(self):
        response = self.client.get('/api/v1/products/?is_upcoming=true')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(
            response.data['results'][0]['name'],
            'Upcoming Product',
        )

    def test_is_upcoming_false_excludes_flagged_products(self):
        response = self.client.get('/api/v1/products/?is_upcoming=false')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(
            response.data['results'][0]['name'],
            'Released Product',
        )

    def test_is_upcoming_absent_returns_all_products(self):
        response = self.client.get('/api/v1/products/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 2)


class ProductWriteSerializerTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='writer@example.com',
            username='writer',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)
        self.user.user_permissions.add(
            Permission.objects.get(codename='add_product'),
            Permission.objects.get(codename='change_product'),
        )

    def _create_product(self, name='Widget', price='10.00'):
        return Product.objects.create(
            name=name,
            current_selling_price=price,
            slug=name.lower(),
        )

    def test_create_accepts_variants(self):
        response = self.client.post(
            '/api/v1/products/',
            {
                'name': 'Widget',
                'current_selling_price': '10.00',
                'variants': [{'sku': 'W-1'}, {'sku': 'W-2'}],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        product = Product.objects.get(name='Widget')
        self.assertEqual(product.variants.count(), 2)
        self.assertEqual(len(response.data['variants']), 2)

    def test_create_records_initial_price_history(self):
        response = self.client.post(
            '/api/v1/products/',
            {'name': 'Widget', 'current_selling_price': '10.00'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        product = Product.objects.get(name='Widget')
        self.assertEqual(product.price_histories.count(), 1)

    def test_create_rejects_duplicate_skus_in_one_payload(self):
        response = self.client.post(
            '/api/v1/products/',
            {
                'name': 'Widget',
                'current_selling_price': '10.00',
                'variants': [{'sku': 'SAME'}, {'sku': 'SAME'}],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('variants', response.data['errors'])
        self.assertFalse(Product.objects.filter(name='Widget').exists())
        self.assertEqual(ProductVariant.objects.filter(sku='SAME').count(), 0)

    def test_create_rejects_duplicate_skus_case_insensitively(self):
        response = self.client.post(
            '/api/v1/products/',
            {
                'name': 'Widget',
                'current_selling_price': '10.00',
                'variants': [{'sku': 'same'}, {'sku': 'SAME'}],
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('variants', response.data['errors'])

    def test_update_with_variants_is_rejected_not_a_server_error(self):
        product = self._create_product()
        ProductVariant.objects.create(product=product, sku='W-1')

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'variants': [{'sku': 'W-2'}]},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('variants', response.data['errors'])
        self.assertEqual(product.variants.count(), 1)

    def test_update_returns_variants_read_only(self):
        product = self._create_product()
        ProductVariant.objects.create(product=product, sku='W-1')

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'name': 'Renamed Widget'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['variants']), 1)
        self.assertEqual(response.data['variants'][0]['sku'], 'W-1')

    def test_update_excludes_inactive_variants_from_response(self):
        product = self._create_product()
        ProductVariant.objects.create(product=product, sku='W-1')
        ProductVariant.objects.create(
            product=product, sku='W-2', is_active=False)

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'name': 'Renamed Widget'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['variants']), 1)

    def test_update_records_price_history_on_change(self):
        product = self._create_product()

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'current_selling_price': '20.00'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(product.price_histories.count(), 1)
        self.assertEqual(
            str(product.price_histories.first().price), '20.00')

    def test_update_skips_price_history_when_price_unchanged(self):
        product = self._create_product()

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'name': 'Renamed Widget'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(product.price_histories.count(), 0)

    def test_update_sets_categories(self):
        product = self._create_product()
        category = Category.objects.create(name='Gadgets')

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'categories': [category.pk]},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(list(product.categories.all()), [category])

    def test_update_leaves_categories_untouched_when_omitted(self):
        product = self._create_product()
        category = Category.objects.create(name='Gadgets')
        product.categories.set([category])

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'name': 'Renamed Widget'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(list(product.categories.all()), [category])

    def test_create_accepts_description_fields(self):
        response = self.client.post(
            '/api/v1/products/',
            {
                'name': 'Widget',
                'current_selling_price': '10.00',
                'description': 'A long description.',
                'short_description': 'A short one.',
                'specifications': 'Weight: 1kg',
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        product = Product.objects.get(name='Widget')
        self.assertEqual(product.description, 'A long description.')
        self.assertEqual(product.short_description, 'A short one.')
        self.assertEqual(product.specifications, 'Weight: 1kg')
        self.assertEqual(response.data['description'], 'A long description.')
        self.assertEqual(response.data['short_description'], 'A short one.')
        self.assertEqual(response.data['specifications'], 'Weight: 1kg')

    def test_description_fields_are_optional_on_create(self):
        response = self.client.post(
            '/api/v1/products/',
            {'name': 'Widget', 'current_selling_price': '10.00'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        product = Product.objects.get(name='Widget')
        self.assertEqual(product.description, '')
        self.assertEqual(product.short_description, '')
        self.assertEqual(product.specifications, '')

    def test_update_changes_description_fields(self):
        product = self._create_product()
        product.description = 'Old description.'
        product.short_description = 'Old short.'
        product.specifications = 'Old specs.'
        product.save()

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {
                'description': 'New description.',
                'short_description': 'New short.',
                'specifications': 'New specs.',
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        product.refresh_from_db()
        self.assertEqual(product.description, 'New description.')
        self.assertEqual(product.short_description, 'New short.')
        self.assertEqual(product.specifications, 'New specs.')

    def test_update_leaves_description_fields_untouched_when_omitted(self):
        product = self._create_product()
        product.description = 'Keep me.'
        product.short_description = 'Keep me too.'
        product.specifications = 'And me.'
        product.save()

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'name': 'Renamed Widget'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        product.refresh_from_db()
        self.assertEqual(product.description, 'Keep me.')
        self.assertEqual(product.short_description, 'Keep me too.')
        self.assertEqual(product.specifications, 'And me.')

    def test_description_fields_can_be_cleared_with_blank_string(self):
        product = self._create_product()
        product.description = 'Remove me.'
        product.save()

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'description': ''},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        product.refresh_from_db()
        self.assertEqual(product.description, '')

    def test_duplicate_name_is_rejected_on_create(self):
        self._create_product(name='Widget')

        response = self.client.post(
            '/api/v1/products/',
            {'name': 'widget', 'current_selling_price': '10.00'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('name', response.data['errors'])

    def test_product_can_keep_its_own_name_on_update(self):
        product = self._create_product(name='Widget')

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'name': 'Widget', 'current_selling_price': '11.00'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_is_out_of_stock_defaults_to_false(self):
        product = self._create_product()
        self.assertFalse(product.is_out_of_stock)

    def test_create_accepts_is_out_of_stock(self):
        response = self.client.post(
            '/api/v1/products/',
            {
                'name': 'Widget',
                'current_selling_price': '10.00',
                'is_out_of_stock': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        product = Product.objects.get(name='Widget')
        self.assertTrue(product.is_out_of_stock)

    def test_update_sets_is_out_of_stock(self):
        product = self._create_product()

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'is_out_of_stock': True},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        product.refresh_from_db()
        self.assertTrue(product.is_out_of_stock)

    def test_list_serializer_includes_is_out_of_stock(self):
        product = self._create_product(name='Widget')
        product.is_out_of_stock = True
        product.save(update_fields=['is_out_of_stock'])

        response = self.client.get('/api/v1/products/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = next(
            r for r in response.data['results']
            if r['name'] == 'Widget'
        )
        self.assertTrue(result['is_out_of_stock'])

    def test_is_upcoming_defaults_to_false(self):
        product = self._create_product()
        self.assertFalse(product.is_upcoming)

    def test_create_accepts_is_upcoming(self):
        response = self.client.post(
            '/api/v1/products/',
            {
                'name': 'Widget',
                'current_selling_price': '10.00',
                'is_upcoming': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        product = Product.objects.get(name='Widget')
        self.assertTrue(product.is_upcoming)

    def test_update_sets_is_upcoming(self):
        product = self._create_product()

        response = self.client.patch(
            f'/api/v1/products/{product.pk}/',
            {'is_upcoming': True},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        product.refresh_from_db()
        self.assertTrue(product.is_upcoming)

    def test_list_serializer_includes_is_upcoming(self):
        product = self._create_product(name='Widget')
        product.is_upcoming = True
        product.save(update_fields=['is_upcoming'])

        response = self.client.get('/api/v1/products/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = next(
            r for r in response.data['results']
            if r['name'] == 'Widget'
        )
        self.assertTrue(result['is_upcoming'])

    def test_write_response_keeps_price_for_upcoming_product(self):
        response = self.client.post(
            '/api/v1/products/',
            {
                'name': 'Widget',
                'current_selling_price': '10.00',
                'is_upcoming': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            str(response.data['current_selling_price']), '10.00'
        )


class ProductUpcomingPriceVisibilityTests(TestCase):
    """The price of an upcoming product is visible only to users
    holding product_api.change_product ("you can see the price iff
    you can set it")."""

    def setUp(self):
        self.client = APIClient()
        self.customer = get_user_model().objects.create_user(
            email='shopper@example.com',
            username='shopper',
            password='secret123',
        )
        self.editor = get_user_model().objects.create_user(
            email='editor@example.com',
            username='editor',
            password='secret123',
        )
        self.editor.user_permissions.add(
            Permission.objects.get(codename='change_product'),
        )
        self.upcoming_product = Product.objects.create(
            name='Upcoming Product',
            current_selling_price='125.00',
            slug='upcoming-product',
            is_upcoming=True,
        )
        ProductPriceHistory.objects.create(
            product=self.upcoming_product,
            price='125.00',
        )
        self.released_product = Product.objects.create(
            name='Released Product',
            current_selling_price='75.00',
            slug='released-product',
        )

    def _list_row(self, name):
        response = self.client.get('/api/v1/products/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return next(
            r for r in response.data['results'] if r['name'] == name
        )

    def test_customer_sees_no_price_for_upcoming_product(self):
        self.client.force_authenticate(user=self.customer)

        row = self._list_row('Upcoming Product')
        self.assertIsNone(row['current_selling_price'])

        response = self.client.get(
            f'/api/v1/products/{self.upcoming_product.pk}/'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data['current_selling_price'])
        self.assertNotIn('price_histories', response.data)

    def test_anonymous_sees_no_price_for_upcoming_product(self):
        self.client.force_authenticate(user=None)

        row = self._list_row('Upcoming Product')
        self.assertIsNone(row['current_selling_price'])

    def test_customer_sees_price_for_released_product(self):
        self.client.force_authenticate(user=self.customer)

        row = self._list_row('Released Product')
        self.assertEqual(str(row['current_selling_price']), '75.00')

    def test_product_editor_sees_upcoming_price(self):
        self.client.force_authenticate(user=self.editor)

        row = self._list_row('Upcoming Product')
        self.assertEqual(str(row['current_selling_price']), '125.00')

        response = self.client.get(
            f'/api/v1/products/{self.upcoming_product.pk}/'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            str(response.data['current_selling_price']), '125.00'
        )
        self.assertNotIn('price_histories', response.data)


class ProductPriceHistoryNotExposedTests(TestCase):
    """The product API never returns the price history (issue #942)."""

    def setUp(self):
        self.client = APIClient()
        user_model = get_user_model()
        self.customer = user_model.objects.create_user(
            email='ph-shopper@example.com', username='ph-shopper',
            password='secret123',
        )
        self.editor = user_model.objects.create_user(
            email='ph-editor@example.com', username='ph-editor',
            password='secret123',
        )
        self.editor.user_permissions.add(
            Permission.objects.get(codename='change_product'),
        )
        self.product = Product.objects.create(
            name='History Product', current_selling_price='50.00',
            slug='history-product',
        )
        ProductPriceHistory.objects.create(
            product=self.product, price='45.00', changed_by=self.editor,
        )
        self.url = f'/api/v1/products/{self.product.pk}/'

    def test_detail_has_no_price_history_for_anyone(self):
        for user in (None, self.customer, self.editor):
            self.client.force_authenticate(user=user)
            response = self.client.get(self.url)
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertNotIn('price_histories', response.data)
            self.assertNotIn('ph-editor', str(response.data))
            self.assertEqual(
                str(response.data['current_selling_price']), '50.00')

    def test_list_has_no_price_history(self):
        response = self.client.get('/api/v1/products/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for row in response.data['results']:
            self.assertNotIn('price_histories', row)

    def test_history_is_still_recorded_on_price_change(self):
        self.client.force_authenticate(user=self.editor)
        before = self.product.price_histories.count()
        response = self.client.patch(
            self.url, {'current_selling_price': '55.00'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.product.price_histories.count(), before + 1)

    def test_detail_runs_no_price_history_query(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as queries:
            self.client.get(self.url)
        self.assertEqual([
            q for q in queries.captured_queries
            if 'productpricehistory' in q['sql'].lower()
        ], [])


class ProductPriceHistoryApiTests(TestCase):
    """Staff read a product's price history through its own endpoint
    (issue #944)."""

    def setUp(self):
        self.client = APIClient()
        user_model = get_user_model()
        self.customer = user_model.objects.create_user(
            email='phapi-shopper@example.com', username='phapi-shopper',
            password='secret123',
        )
        self.staff = user_model.objects.create_user(
            email='phapi-staff@example.com', username='phapi-staff',
            password='secret123',
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_product'),
        )
        self.product = Product.objects.create(
            name='History Api Product', current_selling_price='50.00',
            slug='history-api-product',
        )
        self.other = Product.objects.create(
            name='Other Product', current_selling_price='9.00',
            slug='other-product',
        )
        for price in ('40.00', '45.00', '50.00'):
            ProductPriceHistory.objects.create(
                product=self.product, price=price, changed_by=self.staff,
            )
        ProductPriceHistory.objects.create(product=self.other, price='9.00')
        self.url = f'/api/v1/products/{self.product.pk}/price-history/'

    def test_anonymous_is_refused(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_customer_without_permission_is_refused(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_staff_get_newest_first_for_this_product_only(self):
        self.client.force_authenticate(user=self.staff)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = response.data['results']
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(
            [str(r['price']) for r in rows], ['50.00', '45.00', '40.00'])
        self.assertEqual(
            set(rows[0]), {'id', 'price', 'changed_at', 'changed_by'})
        self.assertEqual(rows[0]['changed_by'], str(self.staff))

    def test_change_without_a_user_has_null_changed_by(self):
        self.client.force_authenticate(user=self.staff)
        url = f'/api/v1/products/{self.other.pk}/price-history/'
        rows = self.client.get(url).data['results']
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]['changed_by'])

    def test_lookup_by_slug_and_unknown_product(self):
        self.client.force_authenticate(user=self.staff)
        response = self.client.get(
            '/api/v1/products/history-api-product/price-history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        response = self.client.get(
            '/api/v1/products/999999/price-history/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_endpoint_is_read_only(self):
        self.client.force_authenticate(user=self.staff)
        response = self.client.post(self.url, {}, format='json')
        self.assertEqual(
            response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_updating_the_price_adds_a_row_visible_here(self):
        editor = get_user_model().objects.create_user(
            email='phapi-editor@example.com', username='phapi-editor',
            password='secret123',
        )
        for codename in ('change_product', 'view_product'):
            editor.user_permissions.add(
                Permission.objects.get(codename=codename))
        self.client.force_authenticate(user=editor)
        patch = self.client.patch(
            f'/api/v1/products/{self.product.pk}/',
            {'current_selling_price': '55.00'}, format='json')
        self.assertEqual(patch.status_code, status.HTTP_200_OK)
        data = self.client.get(self.url).data
        self.assertEqual(data['count'], 4)
        self.assertEqual(str(data['results'][0]['price']), '55.00')
        self.assertEqual(data['results'][0]['changed_by'], str(editor))


class ProductImageApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='image_tester@example.com',
            username='image_tester',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            name='Image Product',
            current_selling_price='10.00',
            slug='image-product',
        )

    def _create_test_image(self, filename='test.png', fmt='PNG'):
        buffer = BytesIO()
        image = PilImage.new('RGB', (100, 100), color=(255, 0, 0))
        image.save(buffer, format=fmt)
        buffer.seek(0)
        return SimpleUploadedFile(
            filename,
            buffer.getvalue(),
            content_type='image/png' if fmt == 'PNG' else 'image/jpeg',
        )

    def test_upload_image_creates_image_and_marks_default(self):
        response = self.client.post(
            '/api/v1/product-images/',
            {
                'product': self.product.id,
                'image': self._create_test_image(),
                'alt_text': 'Front view',
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ProductImage.objects.count(), 1)
        image = ProductImage.objects.get(pk=response.data['id'])
        self.assertTrue(image.is_default)
        self.assertEqual(image.alt_text, 'Front view')

    def test_retrieve_and_list_images(self):
        ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('first.png'),
            alt_text='First image',
            display_order=1,
            is_default=True,
        )
        ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('second.png'),
            alt_text='Second image',
            display_order=2,
        )

        list_response = self.client.get('/api/v1/product-images/')
        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.data['count'], 2)

        retrieve_response = self.client.get(
            f"/api/v1/product-images/{ProductImage.objects.first().id}/"
        )
        self.assertEqual(retrieve_response.status_code, status.HTTP_200_OK)
        self.assertEqual(retrieve_response.data['alt_text'], 'First image')

    def test_update_metadata_works(self):
        image = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('first.png'),
            alt_text='Old alt',
            display_order=1,
            is_default=True,
        )

        response = self.client.patch(
            f'/api/v1/product-images/{image.id}/',
            {'alt_text': 'Updated alt'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        image.refresh_from_db()
        self.assertEqual(image.alt_text, 'Updated alt')

    def test_patch_is_default_unsets_other_defaults(self):
        first = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('first.png'),
            alt_text='First',
            display_order=1,
            is_default=True,
        )
        second = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('second.png'),
            alt_text='Second',
            display_order=2,
        )

        response = self.client.patch(
            f'/api/v1/product-images/{second.id}/',
            {'is_default': True},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

    def test_replace_image_preserves_metadata_and_flags(self):
        image = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('first.png'),
            alt_text='Original alt',
            display_order=3,
            is_default=True,
        )
        original_name = image.image.name

        response = self.client.post(
            f'/api/v1/product-images/{image.id}/replace-image/',
            {'image': self._create_test_image('replacement.png')},
            format='multipart',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        image.refresh_from_db()
        self.assertEqual(image.alt_text, 'Original alt')
        self.assertTrue(image.is_default)
        self.assertEqual(image.display_order, 3)
        self.assertNotEqual(image.image.name, original_name)

    def test_set_default_image_updates_previous_default(self):
        first = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('first.png'),
            alt_text='First',
            display_order=1,
            is_default=True,
        )
        second = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('second.png'),
            alt_text='Second',
            display_order=2,
        )

        response = self.client.post(
            f'/api/v1/product-images/{second.id}/set-default/'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

    def test_reorder_images_keeps_display_order_sequential(self):
        first = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('first.png'),
            alt_text='First',
            display_order=1,
        )
        second = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('second.png'),
            alt_text='Second',
            display_order=2,
        )
        third = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('third.png'),
            alt_text='Third',
            display_order=3,
        )

        response = self.client.post(
            f'/api/v1/product-images/{third.id}/reorder/',
            {'display_order': 1},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        first.refresh_from_db()
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual([first.display_order, second.display_order, third.display_order], [2, 3, 1])

    def test_soft_delete_image_removes_it_from_active_listing(self):
        image = ProductImage.objects.create(
            product=self.product,
            image=self._create_test_image('first.png'),
            alt_text='First',
            display_order=1,
            is_default=True,
        )

        response = self.client.delete(f'/api/v1/product-images/{image.id}/')

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(ProductImage.objects.get(pk=image.pk).is_active)
        self.assertEqual(
            ProductImage.objects.filter(is_active=True).count(),
            0,
        )


class ProductImageQueryCountTests(TestCase):
    """Image list and reorder responses must not query per image."""

    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_superuser(
            email='image_queries@example.com',
            username='image_queries',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            name='Image Product',
            current_selling_price='10.00',
            slug='image-query-product',
        )

    def _create_test_image(self, filename='test.png'):
        buffer = BytesIO()
        PilImage.new('RGB', (100, 100), color=(255, 0, 0)).save(
            buffer, format='PNG',
        )
        return SimpleUploadedFile(
            filename, buffer.getvalue(), content_type='image/png',
        )

    def _create_images(self, count):
        return [
            ProductImage.objects.create(
                product=self.product,
                image=self._create_test_image(f'image-{index}.png'),
                alt_text=f'Image {index}',
                display_order=index,
            )
            for index in range(1, count + 1)
        ]

    def _count_queries(self, call):
        with CaptureQueriesContext(connection) as queries:
            response = call()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return len([
            query for query in queries.captured_queries
            if query['sql'].lstrip().upper().startswith('SELECT')
        ])

    def test_product_images_action_query_count_does_not_grow(self):
        self._create_images(2)
        url = f'/api/v1/products/{self.product.id}/product-images/'
        small = self._count_queries(lambda: self.client.get(url))
        self._create_images(4)
        large = self._count_queries(lambda: self.client.get(url))
        self.assertEqual(small, large)

    def test_reorder_query_count_does_not_grow(self):
        images = self._create_images(2)
        url = f'/api/v1/product-images/{images[0].id}/reorder/'
        small = self._count_queries(
            lambda: self.client.post(url, {'display_order': 1}, format='json')
        )
        images += self._create_images(4)
        large = self._count_queries(
            lambda: self.client.post(url, {'display_order': 1}, format='json')
        )
        # Only SELECTs are counted: reorder writes each image once by
        # design, but reading must not cost a query per image.
        self.assertEqual(small, large)



class ProductImageBusinessRuleTests(TestCase):
    def setUp(self):
        self.product = Product.objects.create(
            name='Business Product',
            current_selling_price='15.00',
            slug='business-product',
        )

    def _create_test_image(self, filename='test.png'):
        buffer = BytesIO()
        image = PilImage.new('RGB', (100, 100), color=(255, 0, 0))
        image.save(buffer, format='PNG')
        buffer.seek(0)
        return SimpleUploadedFile(
            filename,
            buffer.getvalue(),
            content_type='image/png',
        )

    def test_first_uploaded_image_becomes_default(self):
        image = upload_product_image(self.product, self._create_test_image())
        self.assertTrue(image.is_default)

    def test_uploading_additional_images_does_not_change_existing_default(self):
        first = upload_product_image(self.product, self._create_test_image('first.png'))
        second = upload_product_image(self.product, self._create_test_image('second.png'))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertTrue(first.is_default)
        self.assertFalse(second.is_default)

    def test_setting_another_image_as_default_removes_previous_default(self):
        first = upload_product_image(self.product, self._create_test_image('first.png'))
        second = upload_product_image(self.product, self._create_test_image('second.png'))
        set_product_image_default(second)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

    def test_deleting_default_image_promotes_next_available_image(self):
        first = upload_product_image(self.product, self._create_test_image('first.png'))
        second = upload_product_image(self.product, self._create_test_image('second.png'))
        soft_delete_product_image(first)
        second.refresh_from_db()
        self.assertTrue(second.is_default)

    def test_reordering_keeps_display_order_sequential(self):
        first = upload_product_image(self.product, self._create_test_image('first.png'))
        second = upload_product_image(self.product, self._create_test_image('second.png'))
        third = upload_product_image(self.product, self._create_test_image('third.png'))
        reorder_product_images(self.product, third.id, 1)
        first.refresh_from_db()
        second.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual(
            [first.display_order, second.display_order, third.display_order],
            [2, 3, 1],
        )

    def test_delete_keeps_display_order_sequential(self):
        first = upload_product_image(self.product, self._create_test_image('first.png'))
        second = upload_product_image(self.product, self._create_test_image('second.png'))
        third = upload_product_image(self.product, self._create_test_image('third.png'))
        soft_delete_product_image(second)
        first.refresh_from_db()
        third.refresh_from_db()
        self.assertEqual([first.display_order, third.display_order], [1, 2])

    def test_setting_default_via_service_unsets_previous_default(self):
        first = upload_product_image(self.product, self._create_test_image('first.png'))
        second = upload_product_image(self.product, self._create_test_image('second.png'))
        self.assertTrue(first.is_default)
        self.assertFalse(second.is_default)

        set_product_image_default(second)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)


class ProductImageResolutionFilterTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='resolution_tester@example.com',
            username='resolution_tester',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            name='Resolution Product',
            current_selling_price='10.00',
            slug='resolution-product',
        )

    def _create_test_image(self, filename, width, height):
        buffer = BytesIO()
        image = PilImage.new('RGB', (width, height), color=(255, 0, 0))
        image.save(buffer, format='PNG')
        buffer.seek(0)
        return SimpleUploadedFile(
            filename,
            buffer.getvalue(),
            content_type='image/png',
        )

    def test_is_high_resolution_and_is_ratio_mismatch_filter_results(self):
        upload_product_image(
            self.product, self._create_test_image('large.png', 1000, 800),
        )
        upload_product_image(
            self.product, self._create_test_image('small_square.png', 100, 100),  # noqa
        )

        high_res_response = self.client.get(
            '/api/v1/product-images/?is_high_resolution=true'
        )
        self.assertEqual(high_res_response.data['count'], 1)
        self.assertEqual(
            high_res_response.data['results'][0]['width'], 1000,
        )

        ratio_mismatch_response = self.client.get(
            '/api/v1/product-images/?is_ratio_mismatch=true'
        )
        self.assertEqual(ratio_mismatch_response.data['count'], 1)
        self.assertEqual(
            ratio_mismatch_response.data['results'][0]['width'], 1000,
        )

    def test_admin_save_sets_resolution_on_image_upload(self):
        from django.contrib import admin as admin_site

        from product_api.admin import ProductImageAdmin

        image_instance = ProductImage(
            product=self.product,
            image=self._create_test_image('admin_upload.png', 900, 600),
            alt_text='Admin uploaded',
        )

        class _FakeForm:
            changed_data = ['image', 'product', 'alt_text']

        class _FakeRequest:
            user = self.user

        model_admin = ProductImageAdmin(ProductImage, admin_site.site)
        model_admin.save_model(
            _FakeRequest(), image_instance, _FakeForm(), change=False,
        )

        self.assertEqual(image_instance.width, 900)
        self.assertEqual(image_instance.height, 600)


class ProductImageValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='image_validator@example.com',
            username='image_validator',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            name='Validation Product',
            current_selling_price='10.00',
            slug='validation-product',
        )

    def test_large_file_is_rejected(self):
        large_file = SimpleUploadedFile(
            'large.png',
            b'x' * (1024 * 1024 + 1),
            content_type='image/png',
        )
        response = self.client.post(
            '/api/v1/product-images/',
            {
                'product': self.product.id,
                'image': large_file,
            },
            format='multipart',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unsupported_file_type_is_rejected(self):
        response = self.client.post(
            '/api/v1/product-images/',
            {
                'product': self.product.id,
                'image': SimpleUploadedFile(
                    'test.txt',
                    b'hello world',
                    content_type='text/plain',
                ),
            },
            format='multipart',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_valid_image_types_are_accepted(self):
        buffer = BytesIO()
        image = PilImage.new('RGB', (100, 100), color=(255, 0, 0))
        image.save(buffer, format='JPEG')
        buffer.seek(0)

        response = self.client.post(
            '/api/v1/product-images/',
            {
                'product': self.product.id,
                'image': SimpleUploadedFile(
                    'test.jpg',
                    buffer.getvalue(),
                    content_type='image/jpeg',
                ),
            },
            format='multipart',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)


class ProductImagePermissionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='image_permissions@example.com',
            username='image_permissions',
            password='secret123',
        )
        self.product = Product.objects.create(
            name='Permission Product',
            current_selling_price='10.00',
            slug='permission-product',
        )

    def test_public_can_read_images(self):
        image = ProductImage.objects.create(
            product=self.product,
            image=SimpleUploadedFile(
                'test.png',
                b'fake-bytes',
                content_type='image/png',
            ),
            alt_text='Read',
            display_order=1,
            is_default=True,
        )

        list_response = self.client.get('/api/v1/product-images/')
        retrieve_response = self.client.get(
            f'/api/v1/product-images/{image.id}/'
        )

        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(retrieve_response.status_code, status.HTTP_200_OK)

    def test_unauthenticated_create_update_delete_are_rejected(self):
        create_response = self.client.post(
            '/api/v1/product-images/',
            {'product': self.product.id, 'image': SimpleUploadedFile('test.png', b'fake', content_type='image/png')},
            format='multipart',
        )
        self.assertEqual(create_response.status_code, status.HTTP_401_UNAUTHORIZED)

        image = ProductImage.objects.create(
            product=self.product,
            image=SimpleUploadedFile(
                'test.png',
                b'fake-bytes',
                content_type='image/png',
            ),
            alt_text='Delete',
            display_order=1,
            is_default=True,
        )

        update_response = self.client.patch(
            f'/api/v1/product-images/{image.id}/',
            {'alt_text': 'Updated'},
            format='json',
        )
        self.assertEqual(update_response.status_code, status.HTTP_401_UNAUTHORIZED)

        delete_response = self.client.delete(f'/api/v1/product-images/{image.id}/')
        self.assertEqual(delete_response.status_code, status.HTTP_401_UNAUTHORIZED)


class ProductImageResolutionRecalcApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='recalc_tester@example.com',
            username='recalc_tester',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)
        self.user.user_permissions.add(
            Permission.objects.get(codename='change_productimage'),
        )
        self.product = Product.objects.create(
            name='Recalc Product',
            current_selling_price='10.00',
            slug='recalc-product',
        )

    def _create_image_row(self, index):
        buffer = BytesIO()
        image = PilImage.new('RGB', (100, 100), color=(255, 0, 0))
        image.save(buffer, format='PNG')
        buffer.seek(0)
        return ProductImage.objects.create(
            product=self.product,
            image=SimpleUploadedFile(
                'test.png',
                buffer.getvalue(),
                content_type='image/png',
            ),
            alt_text=f'Image {index}',
            display_order=index,
        )

    def test_post_queues_batches_and_returns_202(self):
        first = self._create_image_row(1)
        second = self._create_image_row(2)

        with patch(
            'product_api.views.v1.product_image'
            '.recalculate_product_image_resolution_task'
        ) as mock_task:
            response = self.client.post(
                '/api/v1/product-images/recalculate-resolution/'
            )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['queued'], 2)
        self.assertEqual(response.data['batches'], 1)
        self.assertEqual(len(response.data['run_id']), 32)
        mock_task.delay.assert_called_once()
        batch_ids, run_id = mock_task.delay.call_args[0]
        self.assertEqual(
            sorted(batch_ids), sorted([first.id, second.id]),
        )
        self.assertEqual(run_id, response.data['run_id'])

    def test_post_splits_into_batches(self):
        images = [self._create_image_row(index) for index in range(3)]

        with patch(
            'product_api.views.v1.product_image.RECALC_BATCH_SIZE', 2
        ):
            with patch(
                'product_api.views.v1.product_image'
                '.recalculate_product_image_resolution_task'
            ) as mock_task:
                response = self.client.post(
                    '/api/v1/product-images/recalculate-resolution/'
                )

        self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(response.data['batches'], 2)
        self.assertEqual(mock_task.delay.call_count, 2)
        queued_ids = []
        for call in mock_task.delay.call_args_list:
            queued_ids.extend(call[0][0])
        self.assertEqual(
            sorted(queued_ids),
            sorted(image.id for image in images),
        )

    def test_task_updates_dimensions_and_run_counters(self):
        good = self._create_image_row(1)
        broken = ProductImage.objects.create(
            product=self.product,
            image=SimpleUploadedFile(
                'broken.png',
                b'fake-bytes',
                content_type='image/png',
            ),
            alt_text='Broken',
            display_order=2,
        )
        run_id = start_product_image_recalc_run(2)

        result = recalculate_product_image_resolution_task(
            [good.id, broken.id], run_id,
        )

        self.assertEqual(
            result, {'total': 2, 'updated': 1, 'failed': 1},
        )
        good.refresh_from_db()
        self.assertEqual(good.width, 100)
        self.assertEqual(good.height, 100)
        broken.refresh_from_db()
        self.assertEqual(broken.width, 0)
        self.assertEqual(broken.height, 0)

        run = get_product_image_recalc_run(run_id)
        self.assertEqual(run['total'], 2)
        self.assertEqual(run['processed'], 2)
        self.assertEqual(run['updated'], 1)
        self.assertEqual(run['failed'], 1)
        self.assertTrue(run['completed'])

    def test_status_endpoint_returns_run_counters(self):
        run_id = start_product_image_recalc_run(2)
        record_product_image_recalc_batch(
            run_id, processed=1, updated=1, failed=0,
        )

        response = self.client.get(
            '/api/v1/product-images/recalculate-resolution/'
            f'status/?run_id={run_id}'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total'], 2)
        self.assertEqual(response.data['processed'], 1)
        self.assertEqual(response.data['updated'], 1)
        self.assertEqual(response.data['failed'], 0)
        self.assertFalse(response.data['completed'])

    def test_status_endpoint_unknown_run_returns_404(self):
        response = self.client.get(
            '/api/v1/product-images/recalculate-resolution/'
            'status/?run_id=missing'
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_status_endpoint_requires_run_id(self):
        response = self.client.get(
            '/api/v1/product-images/recalculate-resolution/status/'
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_recalc_actions_require_authentication(self):
        self.client.force_authenticate(user=None)

        post_response = self.client.post(
            '/api/v1/product-images/recalculate-resolution/'
        )
        status_response = self.client.get(
            '/api/v1/product-images/recalculate-resolution/'
            'status/?run_id=whatever'
        )

        self.assertEqual(
            post_response.status_code, status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            status_response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )


class ProductImageBulkOptimizeAsyncApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='optimize_tester@example.com',
            username='optimize_tester',
            password='secret123',
        )
        self.client.force_authenticate(user=self.user)
        self.user.user_permissions.add(
            Permission.objects.get(codename='change_productimage'),
        )
        self.product = Product.objects.create(
            name='Optimize Product',
            current_selling_price='10.00',
            slug='optimize-product',
        )

    def _create_image_row(self, index, size=(800, 600)):
        buffer = BytesIO()
        image = PilImage.new('RGB', size, color=(255, 0, 0))
        image.save(buffer, format='PNG')
        buffer.seek(0)

        return ProductImage.objects.create(
            product=self.product,
            image=SimpleUploadedFile(
                f'optimize-{index}.png',
                buffer.getvalue(),
                content_type='image/png',
            ),
            alt_text=f'Optimize {index}',
            display_order=index,
        )

    def test_post_queues_one_task_per_image(self):
        first = self._create_image_row(1)
        second = self._create_image_row(2)

        with patch(
            'product_api.views.v1.product_image'
            '.optimize_product_image_task'
        ) as task_mock:
            response = self.client.post(
                '/api/v1/product-images/bulk-optimize/async/'
                f'?ids={first.id}&ids={second.id}'
            )

        self.assertEqual(
            response.status_code, status.HTTP_202_ACCEPTED,
        )
        self.assertEqual(response.data['queued'], 2)

        run = get_product_image_optimize_run(response.data['run_id'])
        self.assertEqual(run['total'], 2)
        self.assertEqual(run['processed'], 0)

        self.assertEqual(task_mock.delay.call_count, 2)
        queued_ids = [
            call.args[0] for call in task_mock.delay.call_args_list
        ]
        self.assertEqual(
            sorted(queued_ids), sorted([first.id, second.id]),
        )
        for call in task_mock.delay.call_args_list:
            self.assertEqual(call.args[1], response.data['run_id'])
            self.assertEqual(call.args[2], self.user.id)

    def test_post_rejects_missing_ids(self):
        response = self.client.post(
            '/api/v1/product-images/bulk-optimize/async/'
        )

        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST,
        )

    def test_task_records_per_image_results_and_counters(self):
        large = self._create_image_row(1, size=(800, 600))
        small = self._create_image_row(2, size=(100, 100))

        run_id = start_product_image_optimize_run(
            [large.id, small.id, 999999],
        )

        optimize_product_image_task(large.id, run_id, self.user.id)
        optimize_product_image_task(small.id, run_id, self.user.id)
        optimize_product_image_task(999999, run_id, self.user.id)

        run = get_product_image_optimize_run(run_id)

        self.assertEqual(run['total'], 3)
        self.assertEqual(run['processed'], 3)
        self.assertEqual(run['optimized'], 1)
        self.assertEqual(run['skipped'], 1)
        self.assertEqual(run['not_found'], 1)
        self.assertEqual(run['failed'], 0)
        self.assertTrue(run['completed'])

        results = {item['id']: item for item in run['results']}
        self.assertEqual(results[large.id]['status'], 'optimized')
        self.assertEqual(
            results[large.id]['optimized_dimensions'],
            {'width': 500, 'height': 375},
        )
        self.assertEqual(results[small.id]['status'], 'skipped')
        self.assertEqual(results[999999]['status'], 'not_found')

        large.refresh_from_db()
        self.assertEqual(large.width, 500)
        self.assertEqual(large.height, 375)

    def test_status_returns_counters_and_results(self):
        image = self._create_image_row(1)
        run_id = start_product_image_optimize_run([image.id, 999999])

        optimize_product_image_task(image.id, run_id, self.user.id)

        response = self.client.get(
            f'/api/v1/product-images/bulk-optimize/status/'
            f'?run_id={run_id}'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total'], 2)
        self.assertEqual(response.data['processed'], 1)
        self.assertFalse(response.data['completed'])
        self.assertEqual(len(response.data['results']), 1)

    def test_status_requires_run_id(self):
        response = self.client.get(
            '/api/v1/product-images/bulk-optimize/status/'
        )

        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST,
        )

    def test_status_unknown_run_returns_404(self):
        response = self.client.get(
            '/api/v1/product-images/bulk-optimize/status/'
            '?run_id=whatever'
        )

        self.assertEqual(
            response.status_code, status.HTTP_404_NOT_FOUND,
        )

    def test_async_requires_authentication(self):
        self.client.force_authenticate(user=None)

        post_response = self.client.post(
            '/api/v1/product-images/bulk-optimize/async/?ids=1'
        )
        status_response = self.client.get(
            '/api/v1/product-images/bulk-optimize/status/'
            '?run_id=whatever'
        )

        self.assertEqual(
            post_response.status_code, status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            status_response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )


class ProductCategoriesActionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_superuser(
            email='product-categories@example.com',
            password='pass-1234',
        )
        self.client.force_authenticate(user=self.user)
        self.gadget = Category.objects.create(
            name='Gadget',
            slug='gadget',
        )
        self.kids = Category.objects.create(
            name='Kids',
            slug='kids',
        )
        self.product = Product.objects.create(
            name='Kindle Paperwhite Kids',
            slug='kindle-paperwhite-kids',
            current_selling_price=120,
            is_active=True,
        )
        self.product.categories.add(self.gadget, self.kids)
        self.uncategorized = Product.objects.create(
            name='No Category Product',
            slug='no-category-product',
            current_selling_price=20,
            is_active=True,
        )

    def test_categories_by_product_ids_comma_separated(self):
        response = self.client.get(
            '/api/v1/products/categories/?product_ids='
            f'{self.uncategorized.pk},{self.product.pk}'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        data = response.data['data']
        self.assertEqual(
            [
                (entry['product_id'], entry['product_slug'])
                for entry in data
            ],
            [
                (self.uncategorized.pk, 'no-category-product'),
                (self.product.pk, 'kindle-paperwhite-kids'),
            ],
        )
        self.assertEqual(data[0]['categories'], [])
        self.assertCountEqual(
            data[1]['categories'],
            [
                {'id': self.gadget.pk, 'name': 'Gadget', 'slug': 'gadget'},
                {'id': self.kids.pk, 'name': 'Kids', 'slug': 'kids'},
            ],
        )

    def test_categories_by_product_ids_repeated(self):
        response = self.client.get(
            '/api/v1/products/categories/'
            f'?product_ids={self.product.pk}'
            f'&product_ids={self.uncategorized.pk}'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_categories_by_product_ids_deduplicates(self):
        response = self.client.get(
            '/api/v1/products/categories/?product_ids='
            f'{self.product.pk},{self.product.pk}'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data['data']
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['product_id'], self.product.pk)

    def test_categories_by_slugs(self):
        response = self.client.get(
            '/api/v1/products/categories/?slugs='
            'kindle-paperwhite-kids,no-category-product'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        data = response.data['data']
        self.assertEqual(
            [
                (entry['product_id'], entry['product_slug'])
                for entry in data
            ],
            [
                (self.product.pk, 'kindle-paperwhite-kids'),
                (self.uncategorized.pk, 'no-category-product'),
            ],
        )
        self.assertCountEqual(
            data[0]['categories'],
            [
                {'id': self.gadget.pk, 'name': 'Gadget', 'slug': 'gadget'},
                {'id': self.kids.pk, 'name': 'Kids', 'slug': 'kids'},
            ],
        )
        self.assertEqual(data[1]['categories'], [])

    def test_categories_requires_a_parameter(self):
        response = self.client.get('/api/v1/products/categories/')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_categories_rejects_both_parameters(self):
        response = self.client.get(
            '/api/v1/products/categories/'
            f'?product_ids={self.product.pk}&slugs=no-category-product'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_categories_unknown_product_id_returns_404(self):
        response = self.client.get(
            '/api/v1/products/categories/?product_ids='
            f'{self.product.pk},999999'
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_categories_unknown_slug_returns_404(self):
        response = self.client.get(
            '/api/v1/products/categories/?slugs='
            'kindle-paperwhite-kids,no-such-product'
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_categories_empty_when_product_has_none(self):
        response = self.client.get(
            f'/api/v1/products/categories/?product_ids={self.uncategorized.pk}'
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data['data']
        self.assertEqual(data[0]['product_id'], self.uncategorized.pk)
        self.assertEqual(data[0]['product_slug'], 'no-category-product')
        self.assertEqual(data[0]['categories'], [])


def _grant_perms(user, *codenames):
    for codename in codenames:
        user.user_permissions.add(
            Permission.objects.get(
                codename=codename, content_type__app_label='product_api',
            )
        )
    return get_user_model().objects.get(pk=user.pk)


class GetProductCategoriesServiceTests(TestCase):
    def setUp(self):
        self.gadget = Category.objects.create(name='Gadget', slug='gadget')
        self.product = Product.objects.create(
            name='Reader', slug='reader', current_selling_price=10,
        )
        self.product.categories.add(self.gadget)
        self.bare = Product.objects.create(
            name='Bare', slug='bare', current_selling_price=10,
        )

    def test_looks_up_by_ids_in_request_order(self):
        result = get_product_categories(
            product_ids=[self.bare.pk, self.product.pk],
        )

        self.assertEqual(
            [entry['product_id'] for entry in result],
            [self.bare.pk, self.product.pk],
        )
        self.assertEqual(list(result[0]['categories']), [])
        self.assertEqual(list(result[1]['categories']), [self.gadget])

    def test_looks_up_by_slugs(self):
        result = get_product_categories(slugs=['reader'])

        self.assertEqual(result[0]['product_slug'], 'reader')
        self.assertEqual(result[0]['product_id'], self.product.pk)

    def test_an_unknown_product_raises_not_found(self):
        with self.assertRaises(NotFound):
            get_product_categories(product_ids=[self.product.pk, 999999])

    def test_an_inactive_product_raises_not_found(self):
        Product.objects.filter(pk=self.bare.pk).update(is_active=False)

        with self.assertRaises(NotFound):
            get_product_categories(slugs=['bare'])

    def test_categories_are_prefetched(self):
        with CaptureQueriesContext(connection) as queries:
            result = get_product_categories(
                product_ids=[self.bare.pk, self.product.pk],
            )
            [list(entry['categories']) for entry in result]

        self.assertEqual(len(queries), 2)


class AttributeValueServiceTests(TestCase):
    def setUp(self):
        self.capacity = Attribute.objects.create(name='Capacity')

    def test_matching_ignores_case_spaces_and_hyphens(self):
        first, created = get_or_create_attribute_value(
            attribute=self.capacity, value='16GB',
        )
        self.assertTrue(created)
        for variant in ('16 gb', '16-GB', ' 16_gb '):
            same, created = get_or_create_attribute_value(
                attribute=self.capacity, value=variant,
            )
            self.assertFalse(created)
            self.assertEqual(same.pk, first.pk)

    def test_decimal_point_is_not_ignored(self):
        small, _ = get_or_create_attribute_value(
            attribute=self.capacity, value='1.5TB',
        )
        large, created = get_or_create_attribute_value(
            attribute=self.capacity, value='15TB',
        )
        self.assertTrue(created)
        self.assertNotEqual(small.pk, large.pk)

    def test_numeric_value_and_slug_are_derived(self):
        value, _ = get_or_create_attribute_value(
            attribute=self.capacity, value='3200 MHz',
        )
        self.assertEqual(float(value.numeric_value), 3200.0)
        self.assertEqual(value.slug, '3200-mhz')
        text, _ = get_or_create_attribute_value(
            attribute=self.capacity, value='Integrated',
        )
        self.assertIsNone(text.numeric_value)

    def test_same_value_allowed_under_another_attribute(self):
        other = Attribute.objects.create(name='Cache')
        a, _ = get_or_create_attribute_value(
            attribute=self.capacity, value='16GB',
        )
        b, created = get_or_create_attribute_value(
            attribute=other, value='16GB',
        )
        self.assertTrue(created)
        self.assertNotEqual(a.pk, b.pk)

    def test_attribute_slug_is_stable_after_rename(self):
        self.assertEqual(self.capacity.slug, 'capacity')
        self.capacity.name = 'Memory Capacity'
        self.capacity.save()
        self.capacity.refresh_from_db()
        self.assertEqual(self.capacity.slug, 'capacity')

    def test_delete_attribute_in_use_is_blocked(self):
        value, _ = get_or_create_attribute_value(
            attribute=self.capacity, value='16GB',
        )
        product = Product.objects.create(
            name='Stick', current_selling_price=10,
        )
        ProductAttributeValue.objects.create(product=product, value=value)
        with self.assertRaises(Exception):
            delete_attribute(attribute=self.capacity)
        self.capacity.refresh_from_db()
        self.assertIsNone(self.capacity.deleted_at)


class AttributeApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='attr@example.com', username='attr', password='secret123',
        )
        self.attribute = Attribute.objects.create(name='RAM Type')

    def test_requires_authentication(self):
        response = self.client.get('/api/v1/attributes/')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_requires_model_permission(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.get('/api/v1/attributes/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_view_permission_lists_attributes_with_value_count(self):
        AttributeValue.objects.create(attribute=self.attribute, value='DDR5')
        user = _grant_perms(self.user, 'view_attribute')
        self.client.force_authenticate(user=user)
        response = self.client.get('/api/v1/attributes/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        row = response.data['results'][0]
        self.assertEqual(row['slug'], 'ram-type')
        self.assertEqual(row['values_count'], 1)

    def test_create_rejects_case_insensitive_duplicate_name(self):
        user = _grant_perms(self.user, 'add_attribute')
        self.client.force_authenticate(user=user)
        response = self.client.post(
            '/api/v1/attributes/', {'name': 'ram type'}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_value_create_is_get_or_create(self):
        user = _grant_perms(self.user, 'add_attributevalue')
        self.client.force_authenticate(user=user)
        url = '/api/v1/attribute-values/'
        first = self.client.post(
            url, {'attribute': self.attribute.pk, 'value': 'DDR5'},
            format='json',
        )
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        again = self.client.post(
            url, {'attribute': self.attribute.pk, 'value': ' ddr-5 '},
            format='json',
        )
        self.assertEqual(again.status_code, status.HTTP_200_OK)
        self.assertEqual(again.data['id'], first.data['id'])

    def test_value_rename_to_existing_value_is_rejected(self):
        AttributeValue.objects.create(attribute=self.attribute, value='DDR4')
        other = AttributeValue.objects.create(
            attribute=self.attribute, value='DDR5',
        )
        user = _grant_perms(self.user, 'change_attributevalue')
        self.client.force_authenticate(user=user)
        response = self.client.patch(
            f'/api/v1/attribute-values/{other.pk}/', {'value': 'ddr 4'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_value_used_by_active_product_is_blocked(self):
        value = AttributeValue.objects.create(
            attribute=self.attribute, value='DDR5',
        )
        product = Product.objects.create(
            name='Kit', current_selling_price=10,
        )
        ProductAttributeValue.objects.create(product=product, value=value)
        user = _grant_perms(self.user, 'delete_attributevalue')
        self.client.force_authenticate(user=user)
        url = f'/api/v1/attribute-values/{value.pk}/'
        self.assertEqual(
            self.client.delete(url).status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        product.is_active = False
        product.save()
        self.assertEqual(
            self.client.delete(url).status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.assertFalse(
            ProductAttributeValue.objects.filter(value=value).exists()
        )


class ProductAttributeFilterTests(TestCase):
    """attr_ list filter, facets and product read/write."""

    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email='pa@example.com', username='pa', password='secret123',
        )
        self.user.user_permissions.add(
            Permission.objects.get(codename='change_product'),
        )
        self.ram = Category.objects.create(name='RAM')
        self.other = Category.objects.create(name='Monitor')
        self.ram_type = Attribute.objects.create(
            name='RAM Type', display_order=1,
        )
        self.capacity = Attribute.objects.create(
            name='Capacity', display_order=2,
        )
        self.notes = Attribute.objects.create(
            name='Notes', is_filterable=False, display_order=3,
        )
        self.ddr4 = AttributeValue.objects.create(
            attribute=self.ram_type, value='DDR4',
        )
        self.ddr5 = AttributeValue.objects.create(
            attribute=self.ram_type, value='DDR5',
        )
        self.gb16 = AttributeValue.objects.create(
            attribute=self.capacity, value='16GB',
        )
        self.gb32 = AttributeValue.objects.create(
            attribute=self.capacity, value='32GB',
        )
        self.gb8 = AttributeValue.objects.create(
            attribute=self.capacity, value='8GB',
        )
        self.note = AttributeValue.objects.create(
            attribute=self.notes, value='Boxed',
        )
        self.p1 = self._product('A', self.ram, self.ddr4, self.gb16)
        self.p2 = self._product('B', self.ram, self.ddr5, self.gb16)
        self.p3 = self._product(
            'C', self.ram, self.ddr5, self.gb32, self.note,
        )
        self.p4 = self._product('D', self.other, self.ddr5, self.gb8)

    def _product(self, name, category, *values):
        product = Product.objects.create(
            name=name, current_selling_price=100,
        )
        product.categories.add(category)
        for value in values:
            ProductAttributeValue.objects.create(product=product, value=value)
        return product

    def _list_ids(self, query):
        response = self.client.get(f'/api/v1/products/?{query}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {row['id'] for row in response.data['results']}

    def _facets(self, query):
        response = self.client.get(
            f'/api/v1/products/attribute-facets/?{query}'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return {
            facet['slug']: {
                value['slug']: (value['count'], value['selected'])
                for value in facet['values']
            }
            for facet in response.data
        }

    def test_or_within_attribute_and_across_attributes(self):
        ram = f'categories={self.ram.pk}'
        self.assertEqual(
            self._list_ids(f'{ram}&attr_ram-type=ddr4,ddr5'),
            {self.p1.pk, self.p2.pk, self.p3.pk},
        )
        self.assertEqual(
            self._list_ids(f'{ram}&attr_ram-type=ddr5&attr_capacity=16gb'),
            {self.p2.pk},
        )

    def test_unknown_value_matches_nothing(self):
        self.assertEqual(self._list_ids('attr_ram-type=ddr9'), set())

    def test_facets_are_scoped_to_the_category(self):
        facets = self._facets(f'categories={self.ram.pk}')
        self.assertEqual(
            facets['ram-type'],
            {'ddr4': (1, False), 'ddr5': (2, False)},
        )
        self.assertNotIn('8gb', facets['capacity'])

    def test_facets_exclude_non_filterable_attributes(self):
        self.assertNotIn('notes', self._facets(f'categories={self.ram.pk}'))

    def test_facet_counts_are_disjunctive(self):
        facets = self._facets(
            f'categories={self.ram.pk}&attr_ram-type=ddr5'
        )
        # Own selection ignored: DDR4 still shows what it would add.
        self.assertEqual(
            facets['ram-type'],
            {'ddr4': (1, False), 'ddr5': (2, True)},
        )
        # Other attributes are narrowed by the DDR5 selection.
        self.assertEqual(
            facets['capacity'],
            {'16gb': (1, False), '32gb': (1, False)},
        )

    def test_selected_value_without_matches_is_still_returned(self):
        facets = self._facets(
            f'categories={self.ram.pk}&attr_capacity=8gb'
        )
        self.assertEqual(facets['capacity']['8gb'], (0, True))

    def test_facets_are_public_and_ordered(self):
        response = self.client.get(
            f'/api/v1/products/attribute-facets/?categories={self.ram.pk}'
        )
        self.assertEqual(
            [facet['slug'] for facet in response.data],
            ['ram-type', 'capacity'],
        )
        values = [v['slug'] for v in response.data[1]['values']]
        self.assertEqual(values, ['16gb', '32gb'])

    def test_product_detail_groups_attributes(self):
        response = self.client.get(f'/api/v1/products/{self.p3.pk}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        attributes = response.data['attributes']
        self.assertEqual(
            [(a['slug'], [v['value'] for v in a['values']])
             for a in attributes],
            [('ram-type', ['DDR5']), ('capacity', ['32GB']),
             ('notes', ['Boxed'])],
        )

    def test_product_update_replaces_attribute_values(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.patch(
            f'/api/v1/products/{self.p1.pk}/',
            {'attribute_value_ids': [self.ddr5.pk, self.gb32.pk]},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            set(self.p1.attribute_values.values_list('value_id', flat=True)),
            {self.ddr5.pk, self.gb32.pk},
        )
        self.assertEqual(
            [a['slug'] for a in response.data['attributes']],
            ['ram-type', 'capacity'],
        )

    def test_product_update_without_field_keeps_values(self):
        self.client.force_authenticate(user=self.user)
        self.client.patch(
            f'/api/v1/products/{self.p1.pk}/', {'name': 'A2'},
            format='json',
        )
        self.assertEqual(self.p1.attribute_values.count(), 2)

    def test_deleted_value_is_rejected_on_write(self):
        self.gb8.soft_delete()
        self.client.force_authenticate(user=self.user)
        response = self.client.patch(
            f'/api/v1/products/{self.p1.pk}/',
            {'attribute_value_ids': [self.gb8.pk]},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)



class ShortDescriptionParserTests(TestCase):
    def test_extracts_key_value_list_items(self):
        html = (
            '<ul><li><strong>RAM:</strong> 8GB&nbsp;DDR4</li>'
            '<li>No colon here</li>'
            '<li>Storage: 512GB SSD, Bus: PCIe</li>'
            '<li>Empty:</li></ul>'
        )
        self.assertEqual(
            extract_short_description_pairs(html),
            [('RAM', '8GB DDR4'), ('Storage', '512GB SSD, Bus: PCIe')],
        )

    def test_skip_rules(self):
        self.assertEqual(skip_reason('Model', 'X1'), 'skipped_key')
        self.assertEqual(skip_reason('Regular Price', '100'), 'skipped_key')
        self.assertEqual(skip_reason('Brand', 'Acme'), 'skipped_key')
        self.assertEqual(skip_reason('Capacity', 'N/A'), 'empty_value')
        self.assertEqual(skip_reason('21', '9'), 'invalid_key')
        self.assertEqual(
            skip_reason('Max Discharge Current for five seconds', '3A'),
            'long_key',
        )
        self.assertEqual(skip_reason('Capacity', 'x' * 256), 'long_value')
        self.assertIsNone(skip_reason('Capacity', '1TB'))


class ImportShortDescriptionAttributesCommandTests(TestCase):
    def setUp(self):
        self.laptop = Product.objects.create(
            name='Laptop', current_selling_price='10.00', slug='laptop',
            short_description=(
                '<ul><li>Ram: 8GB</li><li>Model: L1</li>'
                '<li>Display: IPS</li></ul>'
            ),
        )
        self.other = Product.objects.create(
            name='Other', current_selling_price='10.00', slug='other',
            short_description='<ul><li>RAM: 8 gb</li></ul>',
        )
        self.plain = Product.objects.create(
            name='Plain', current_selling_price='10.00', slug='plain',
            short_description='<p>No bullets</p>',
        )

    def _run(self, *args):
        out = StringIO()
        call_command(
            'import_short_description_attributes', *args, stdout=out,
        )
        return out.getvalue()

    def _value_names(self, product):
        return sorted(
            (link.value.attribute.name, link.value.value)
            for link in ProductAttributeValue.objects.filter(product=product)
        )

    def test_dry_run_writes_nothing(self):
        output = self._run('--dry-run')
        self.assertIn('DRY RUN', output)
        self.assertIn('Would create attributes: 2', output)
        self.assertFalse(Attribute.objects.exists())
        self.assertFalse(ProductAttributeValue.objects.exists())

    def test_imports_spec_only_attributes_and_merges_variants(self):
        self._run()
        ram = Attribute.objects.get(slug='ram')
        self.assertEqual(ram.name, 'RAM')
        self.assertFalse(ram.is_filterable)
        self.assertEqual(ram.values.count(), 1)
        self.assertEqual(
            self._value_names(self.laptop),
            [('Display', 'IPS'), ('RAM', '8GB')],
        )
        self.assertEqual(self._value_names(self.other), [('RAM', '8GB')])
        self.assertFalse(Attribute.objects.filter(name='Model').exists())
        self.laptop.refresh_from_db()
        self.assertIn('Model: L1', self.laptop.short_description)

    def test_rerun_is_idempotent_and_keeps_existing_values(self):
        colour = Attribute.objects.create(name='Colour')
        black, _ = get_or_create_attribute_value(
            attribute=colour, value='Black',
        )
        ProductAttributeValue.objects.create(product=self.laptop, value=black)

        self._run()
        first = ProductAttributeValue.objects.count()
        output = self._run()

        self.assertEqual(ProductAttributeValue.objects.count(), first)
        self.assertIn('Created product links: 0', output)
        self.assertIn(('Colour', 'Black'), self._value_names(self.laptop))

    def test_existing_attribute_is_reused_by_name(self):
        existing = Attribute.objects.create(name='ram', is_filterable=True)
        self._run()
        self.assertEqual(Attribute.objects.filter(slug='ram').count(), 1)
        existing.refresh_from_db()
        self.assertTrue(existing.is_filterable)
        self.assertEqual(existing.values.count(), 1)

    def test_min_products_and_report(self):
        report = self._tmp_report()
        self._run('--min-products', '2', '--report', report)
        self.assertEqual(
            list(Attribute.objects.values_list('name', flat=True)), ['RAM'],
        )
        with open(report, encoding='utf-8') as fp:
            content = fp.read()
        self.assertIn('RAM,yes,2,1', content)
        self.assertIn('Display,no,1,1', content)

    def test_alias_variants_share_one_attribute(self):
        self.other.short_description = (
            '<ul><li>Dimension: 10cm</li><li>Colours: Red</li></ul>'
        )
        self.other.save()
        self.plain.short_description = (
            '<ul><li>Dimensions: 20cm</li><li>Color: Blue</li></ul>'
        )
        self.plain.save()

        self._run()

        self.assertEqual(
            Attribute.objects.filter(name__iexact='dimensions').count(), 1,
        )
        self.assertEqual(Attribute.objects.get(name='Color').values.count(), 2)
        self.assertEqual(
            self._value_names(self.plain),
            [('Color', 'Blue'), ('Dimensions', '20cm')],
        )

    def test_category_scope(self):
        category = Category.objects.create(name='Phones', slug='phones')
        self.other.categories.add(category)
        self._run('--category', str(category.pk))
        self.assertFalse(
            ProductAttributeValue.objects.filter(product=self.laptop).exists()
        )
        self.assertEqual(self._value_names(self.other), [('RAM', '8 gb')])

    def _tmp_report(self):
        handle, path = tempfile.mkstemp(suffix='.csv')
        os.close(handle)
        self.addCleanup(os.remove, path)
        return path


class ProductImageVariantTests(TestCase):
    """Small (400) and medium (800) copies made at upload (issue #774)."""

    def setUp(self):
        from django.test import override_settings

        self._media = tempfile.TemporaryDirectory()
        self.addCleanup(self._media.cleanup)
        override = override_settings(MEDIA_ROOT=self._media.name)
        override.enable()
        self.addCleanup(override.disable)
        self.user = get_user_model().objects.create_user(
            email='variants@example.com', username='variants',
            password='secret123',
        )
        self.product = Product.objects.create(
            name='Variant Product', current_selling_price='10.00',
            slug='variant-product',
        )

    def make_file(self, name, width, height, fmt='JPEG'):
        buffer = BytesIO()
        PilImage.new('RGB', (width, height), (10, 120, 200)).save(
            buffer, format=fmt)
        return SimpleUploadedFile(
            name, buffer.getvalue(), content_type=f'image/{fmt.lower()}')

    def dims(self, field):
        with PilImage.open(field.path) as image:
            return image.size, image.format

    def test_large_image_gets_both_copies(self):
        image = upload_product_image(
            self.product, self.make_file('big.jpg', 1250, 1000))
        image.refresh_from_db()
        self.assertEqual(self.dims(image.image_small), ((400, 320), 'WEBP'))
        self.assertEqual(self.dims(image.image_medium), ((800, 640), 'WEBP'))
        # The original is untouched.
        self.assertEqual((image.width, image.height), (1250, 1000))

    def test_medium_image_gets_only_the_small_copy(self):
        image = upload_product_image(
            self.product, self.make_file('mid.jpg', 600, 600))
        image.refresh_from_db()
        self.assertTrue(image.image_small)
        self.assertFalse(image.image_medium)

    def test_small_image_gets_no_copy(self):
        image = upload_product_image(
            self.product, self.make_file('tiny.png', 300, 200, 'PNG'))
        image.refresh_from_db()
        self.assertFalse(image.image_small)
        self.assertFalse(image.image_medium)

    def test_replace_rebuilds_and_removes_old_copies(self):
        image = upload_product_image(
            self.product, self.make_file('big.jpg', 1250, 1000))
        old_small = image.image_small.path
        with self.captureOnCommitCallbacks(execute=True):
            replace_product_image(
                image, self.make_file('new.jpg', 900, 900))
        image.refresh_from_db()
        self.assertEqual(self.dims(image.image_small)[0], (400, 400))
        self.assertEqual(self.dims(image.image_medium)[0], (800, 800))
        self.assertFalse(os.path.exists(old_small))

    def test_failure_does_not_fail_the_upload(self):
        with patch(
            'product_api.services.product_image_variants.'
            'build_product_image_variants',
            side_effect=RuntimeError('boom'),
        ):
            image = upload_product_image(
                self.product, self.make_file('big.jpg', 1250, 1000))
        image.refresh_from_db()
        self.assertTrue(image.image)
        self.assertFalse(image.image_small)

    def test_api_returns_the_variants(self):
        image = upload_product_image(
            self.product, self.make_file('big.jpg', 1250, 1000))
        self.user.is_superuser = True
        self.user.save()
        client = APIClient()
        client.force_authenticate(self.user)
        data = client.get(
            f'/api/v1/product-images/{image.id}/').json()
        self.assertTrue(data['image_small'].startswith('http'))
        self.assertTrue(data['image_small'].endswith('.webp'))
        self.assertTrue(data['image_medium'].endswith('.webp'))
        self.assertFalse(data['image'].endswith('.webp'))
        listing = client.get('/api/v1/products/').json()
        rows = listing['results'] if isinstance(listing, dict) else listing
        default = next(
            row['default_image'] for row in rows
            if row.get('id') == self.product.id)
        self.assertTrue(default['image_small'].endswith('.webp'))
        self.assertEqual(default['width'], 1250)

    def test_command_backfills_idempotently(self):
        image = upload_product_image(
            self.product, self.make_file('big.jpg', 1250, 1000))
        ProductImage.objects.filter(pk=image.pk).update(
            image_small=None, image_medium=None)
        out = StringIO()
        call_command('generate_product_image_variants', '--dry-run',
                     stdout=out)
        self.assertIn('1 image(s) would be processed', out.getvalue())
        image.refresh_from_db()
        self.assertFalse(image.image_small)

        out = StringIO()
        call_command('generate_product_image_variants', stdout=out)
        self.assertIn('1 done, 0 failed', out.getvalue())
        image.refresh_from_db()
        self.assertTrue(image.image_small)
        self.assertTrue(image.image_medium)

        out = StringIO()
        call_command('generate_product_image_variants', stdout=out)
        self.assertIn('0 image(s) processed', out.getvalue())


class ProductPriceSortHidesUpcomingPriceTests(TestCase):
    """Sorting by price must not reveal an upcoming product's hidden
    price (issue #817)."""

    def setUp(self):
        self.client = APIClient()
        self.customer = get_user_model().objects.create_user(
            email='sorter@example.com',
            username='sorter',
            password='secret123',
        )
        self.editor = get_user_model().objects.create_user(
            email='sort-editor@example.com',
            username='sort-editor',
            password='secret123',
        )
        self.editor.user_permissions.add(
            Permission.objects.get(codename='change_product'),
        )
        self.cheap = self._product('Cheap', '10.00')
        self.mid_upcoming = self._product(
            'Upcoming Mid', '125.00', is_upcoming=True)
        self.pricey = self._product('Pricey', '200.00')
        self.top_upcoming = self._product(
            'Upcoming Top', '999.00', is_upcoming=True)
        self.low_upcoming = self._product(
            'Upcoming Low', '1.00', is_upcoming=True)

    def _product(self, name, price, **extra):
        return Product.objects.create(
            name=name,
            slug=name.lower().replace(' ', '-'),
            current_selling_price=price,
            **extra,
        )

    def _names(self, ordering):
        response = self.client.get(f'/api/v1/products/?ordering={ordering}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return [r['name'] for r in response.data['results']]

    def test_customer_price_low_puts_upcoming_last_by_id(self):
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(
            self._names('price_low'),
            ['Cheap', 'Pricey',
             'Upcoming Mid', 'Upcoming Top', 'Upcoming Low'],
        )

    def test_customer_price_high_puts_upcoming_last_by_id(self):
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(
            self._names('price_high'),
            ['Pricey', 'Cheap',
             'Upcoming Mid', 'Upcoming Top', 'Upcoming Low'],
        )

    def test_upcoming_order_does_not_depend_on_their_price(self):
        """Both directions give the upcoming rows in the same order, and
        that order is creation order, not 125 < 999 < 1 or its reverse."""
        self.client.force_authenticate(user=self.customer)
        low = self._names('price_low')[-3:]
        high = self._names('price_high')[-3:]
        self.assertEqual(low, high)
        self.assertEqual(
            low, ['Upcoming Mid', 'Upcoming Top', 'Upcoming Low'])

    def test_anonymous_gets_the_same_hidden_order(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(
            self._names('price_low'),
            ['Cheap', 'Pricey',
             'Upcoming Mid', 'Upcoming Top', 'Upcoming Low'],
        )

    def test_editor_keeps_the_real_price_order(self):
        self.client.force_authenticate(user=self.editor)
        self.assertEqual(
            self._names('price_low'),
            ['Upcoming Low', 'Cheap', 'Upcoming Mid',
             'Pricey', 'Upcoming Top'],
        )
        self.assertEqual(
            self._names('price_high'),
            ['Upcoming Top', 'Pricey', 'Upcoming Mid',
             'Cheap', 'Upcoming Low'],
        )


class AttributeAdminDeleteGuardTests(TestCase):
    """The Django admin must not hard-delete attributes (issue #862)."""

    def setUp(self):
        self.admin_user = get_user_model().objects.create_superuser(
            email='attr-admin@example.com', username='attr-admin',
            password='secret123',
        )
        self.client.force_login(self.admin_user)
        self.attribute = Attribute.objects.create(name='Socket')
        self.value, _ = get_or_create_attribute_value(
            attribute=self.attribute, value='AM5',
        )
        self.product = Product.objects.create(
            name='Board', current_selling_price='10.00', slug='board',
        )
        self.link = ProductAttributeValue.objects.create(
            product=self.product, value=self.value,
        )

    def _post_delete(self, name, obj):
        url = reverse(
            f'admin:product_api_{name}_delete', args=[obj.pk]
        )
        return self.client.post(url, {'post': 'yes'})

    def test_attribute_delete_is_refused(self):
        self.assertEqual(
            self._post_delete('attribute', self.attribute).status_code, 403
        )
        self.assertTrue(
            Attribute.objects.filter(pk=self.attribute.pk).exists()
        )
        self.assertTrue(
            ProductAttributeValue.objects.filter(pk=self.link.pk).exists()
        )

    def test_attribute_value_delete_is_refused(self):
        self.assertEqual(
            self._post_delete('attributevalue', self.value).status_code, 403
        )
        self.assertTrue(
            ProductAttributeValue.objects.filter(pk=self.link.pk).exists()
        )

    def test_product_attribute_link_delete_is_refused(self):
        self.assertEqual(
            self._post_delete(
                'productattributevalue', self.link
            ).status_code,
            403,
        )
        self.assertTrue(
            ProductAttributeValue.objects.filter(pk=self.link.pk).exists()
        )

    def test_bulk_delete_action_is_not_offered(self):
        self.client.post(
            reverse('admin:product_api_attribute_changelist'),
            {
                'action': 'delete_selected',
                '_selected_action': [self.attribute.pk],
                'post': 'yes',
            },
        )
        self.assertTrue(
            Attribute.objects.filter(pk=self.attribute.pk).exists()
        )


class RestockInsightApiTests(TestCase):
    # cover_days=90 flags a product with 1 unit left against 10 sold.
    URL = '/api/v1/products/reports/restock-insight/?cover_days=90'

    def setUp(self):
        User = get_user_model()
        self.client = APIClient()
        self.customer_user = User.objects.create_user(
            email='shopper@example.com', username='shopper',
            password='secret123', role='CUSTOMER',
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user
        )
        self.staff = User.objects.create_user(
            email='restock-staff@example.com', username='restockstaff',
            password='secret123', is_staff=True,
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_product')
        )
        self.product = Product.objects.create(
            name='Restock Product', current_selling_price='10.00',
            slug='restock-product',
        )
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='RESTOCK-1',
        )
        sale = Sale.objects.create(
            customer=self.customer,
            sale_date=timezone.now().date(),
            status=SaleStatus.PENDING,
            channel=Sale.SaleChannel.WEBSITE,
            subtotal_amount=Decimal('100.00'),
            shipping_amount=Decimal('0.00'),
            total_amount=Decimal('100.00'),
        )
        SaleItem.objects.create(
            sale=sale, product_variant=self.variant, quantity=10,
            unit_price=Decimal('10.00'), line_total=Decimal('100.00'),
        )

    def _movement(self, quantity, **extra):
        return InventoryMovement.objects.create(
            product_variant=self.variant, quantity=quantity,
            movement_type=MovementType.OPENING, **extra
        )

    def test_it_refuses_an_anonymous_request(self):
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_it_refuses_a_customer_account(self):
        self._movement(1)
        self.client.force_authenticate(user=self.customer_user)
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_it_refuses_staff_without_view_product(self):
        other = get_user_model().objects.create_user(
            email='nopermission@example.com', username='nopermission',
            password='secret123', is_staff=True,
        )
        self.client.force_authenticate(user=other)
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_it_serves_staff_holding_view_product(self):
        self._movement(1)
        self.client.force_authenticate(user=self.staff)
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data['data']['products']), 1)

    def test_stock_ignores_inactive_movements(self):
        self._movement(1)
        self._movement(1000, is_active=False)
        self.client.force_authenticate(user=self.staff)
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        products = resp.data['data']['products']
        self.assertEqual(len(products), 1)
        self.assertEqual(products[0]['current_stock'], 1)


class ProductOverviewReportTests(TestCase):
    """GET /api/v1/products/reports/overview/ (issue #914)."""

    URL = '/api/v1/products/reports/overview/'

    def setUp(self):
        self.client = APIClient()
        User = get_user_model()
        self.staff = User.objects.create_user(
            email='overview@example.com', username='overview',
            password='secret123')
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_product'))
        self.customer = User.objects.create_user(
            email='cust-overview@example.com', username='cust-overview',
            password='secret123')

        self.category = Category.objects.create(
            name='Overview Cat', slug='overview-cat')
        self.brand = Brand.objects.create(name='Overview Brand')

        # Complete product: image, category and brand.
        self.complete = self._product('complete', brand=self.brand)
        self.complete.categories.add(self.category)
        ProductImage.objects.create(
            product=self.complete,
            image=SimpleUploadedFile('c.png', b'x'),
            is_default=True,
        )
        # No image, no category, no brand.
        self.bare = self._product('bare')
        # Flags.
        self.out = self._product('out', is_out_of_stock=True)
        self.upcoming = self._product(
            'upcoming', price='0.00', is_upcoming=True)
        self.zero = self._product('zero', price='0.00')
        # Soft-deleted: never counted.
        self.deleted = self._product('deleted', price='0.00')
        self.deleted.soft_delete()

    def _product(self, slug, price='10.00', brand=None, **extra):
        return Product.objects.create(
            name=slug, slug=slug, current_selling_price=price,
            brand=brand, **extra)

    def test_requires_authentication_and_view_product(self):
        self.assertEqual(
            self.client.get(self.URL).status_code,
            status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(
            self.client.get(self.URL).status_code,
            status.HTTP_403_FORBIDDEN)

    def test_counts_cover_active_products_only(self):
        self.client.force_authenticate(user=self.staff)
        data = self.client.get(self.URL).data

        self.assertEqual(data['total'], 5)
        self.assertEqual(data['new_last_30_days'], 5)
        self.assertEqual(data['out_of_stock'], 1)
        self.assertEqual(data['upcoming'], 1)
        self.assertEqual(data['available'], 3)
        # The upcoming product's price is hidden, so it is not counted.
        self.assertEqual(data['zero_price'], 1)

    def test_needs_attention_counts_missing_image_category_brand(self):
        self.client.force_authenticate(user=self.staff)
        data = self.client.get(self.URL).data

        # Everything except `complete` lacks all three.
        self.assertEqual(data['needs_attention'], 4)
        self.assertEqual(data['no_image'], 4)
        self.assertEqual(data['no_category'], 4)
        self.assertEqual(data['no_brand'], 4)

    def test_no_warranty_is_counted_on_its_own(self):
        self.client.force_authenticate(user=self.staff)
        data = self.client.get(self.URL).data
        self.assertEqual(data['no_warranty'], 5)

        Product.objects.filter(pk=self.complete.pk).update(warranty='1 Year')
        data = self.client.get(self.URL).data

        self.assertEqual(data['no_warranty'], 4)
        # Not part of needs_attention (complete is already complete).
        self.assertEqual(data['needs_attention'], 4)
        # The same rule as the has_warranty=false list filter.
        listed = self.client.get('/api/v1/products/?has_warranty=false')
        self.assertEqual(data['no_warranty'], listed.data['count'])

    def test_inactive_image_and_deleted_category_do_not_count(self):
        ProductImage.objects.filter(product=self.complete).update(
            is_active=False)
        self.category.soft_delete()
        self.client.force_authenticate(user=self.staff)
        data = self.client.get(self.URL).data

        self.assertEqual(data['no_image'], 5)
        self.assertEqual(data['no_category'], 5)
        self.assertEqual(data['no_brand'], 4)
        self.assertEqual(data['needs_attention'], 5)

    def test_cross_app_figures_are_null_without_their_permission(self):
        self.client.force_authenticate(user=self.staff)
        data = self.client.get(self.URL).data

        self.assertIsNone(data['pending_reviews'])
        self.assertIsNone(data['unanswered_questions'])
        self.assertIsNone(data['best_seller_30d'])

    def test_cross_app_figures_with_permissions(self):
        from product_question_api.models import (
            ProductQuestion, ProductQuestionStatus,
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_review'),
            Permission.objects.get(codename='view_productquestion'),
        )
        Review.objects.create(
            product=self.complete, created_by=self.customer,
            updated_by=self.customer, rating=5, title='T', body='B',
            status=ModerationStatus.PENDING)
        Review.objects.create(
            product=self.complete, created_by=self.staff,
            updated_by=self.staff, rating=4, title='T', body='B',
            status=ModerationStatus.APPROVED)
        ProductQuestion.objects.create(
            product=self.complete, asker_name='A', question='Q?',
            status=ProductQuestionStatus.PENDING)
        ProductQuestion.objects.create(
            product=self.complete, asker_name='B', question='Q2?',
            answer='Yes', status=ProductQuestionStatus.PUBLISHED)

        self.client.force_authenticate(user=self.staff)
        data = self.client.get(self.URL).data

        self.assertEqual(data['pending_reviews'], 1)
        self.assertEqual(data['unanswered_questions'], 1)

    def test_best_seller_needs_view_sale_and_ignores_cancelled(self):
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_sale'))
        variant = ProductVariant.objects.create(
            product=self.complete, sku='OV-1')
        self._sale(variant, 3, SaleStatus.DELIVERED)
        self._sale(variant, 50, SaleStatus.CANCELLED)

        self.client.force_authenticate(user=self.staff)
        best = self.client.get(self.URL).data['best_seller_30d']

        self.assertEqual(best['slug'], 'complete')
        self.assertEqual(best['sold_units'], 3)

    def test_best_seller_null_when_nothing_sold(self):
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_sale'))
        self.client.force_authenticate(user=self.staff)

        self.assertIsNone(self.client.get(self.URL).data['best_seller_30d'])

    def _sale(self, variant, quantity, sale_status):
        profile, _ = CustomerProfile.objects.get_or_create(
            user=self.customer)
        sale = Sale.objects.create(
            customer=profile,
            sale_date=timezone.now().date(), status=sale_status,
            channel=Sale.SaleChannel.WEBSITE,
            subtotal_amount=Decimal('100.00'),
            shipping_amount=Decimal('0.00'),
            total_amount=Decimal('100.00'))
        SaleItem.objects.create(
            sale=sale, product_variant=variant, quantity=quantity,
            unit_price=Decimal('10.00'),
            line_total=Decimal(quantity * 10))
        return sale


class ProductHasImageCategoryFilterTests(TestCase):
    """?has_image= and ?has_category= on the product list (issue #916)."""

    def setUp(self):
        self.client = APIClient()
        self.category = Category.objects.create(
            name='Filter Cat', slug='filter-cat')
        self.complete = self._product('complete')
        self.complete.categories.add(self.category)
        ProductImage.objects.create(
            product=self.complete,
            image=SimpleUploadedFile('c.png', b'x'),
            is_default=True,
        )
        self.bare = self._product('bare')

    def _product(self, slug):
        return Product.objects.create(
            name=slug, slug=slug, current_selling_price='10.00')

    def _slugs(self, query):
        response = self.client.get(f'/api/v1/products/?{query}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return sorted(item['slug'] for item in response.data['results'])

    def test_has_image_false_lists_products_without_an_active_image(self):
        self.assertEqual(self._slugs('has_image=false'), ['bare'])

    def test_has_image_true_lists_products_with_an_image(self):
        self.assertEqual(self._slugs('has_image=true'), ['complete'])

    def test_an_inactive_image_does_not_count(self):
        ProductImage.objects.filter(product=self.complete).update(
            is_active=False)

        self.assertEqual(
            self._slugs('has_image=false'), ['bare', 'complete'])

    def test_has_category_false_lists_products_without_a_category(self):
        self.assertEqual(self._slugs('has_category=false'), ['bare'])
        self.assertEqual(self._slugs('has_category=true'), ['complete'])

    def test_a_deleted_category_does_not_count(self):
        self.category.soft_delete()

        self.assertEqual(
            self._slugs('has_category=false'), ['bare', 'complete'])

    def test_filters_agree_with_the_overview_counts(self):
        user = get_user_model().objects.create_user(
            email='f916@example.com', username='f916', password='secret123')
        user.user_permissions.add(
            Permission.objects.get(codename='view_product'))
        self.client.force_authenticate(user=user)
        overview = self.client.get('/api/v1/products/reports/overview/').data

        self.assertEqual(
            overview['no_image'], len(self._slugs('has_image=false')))
        self.assertEqual(
            overview['no_category'], len(self._slugs('has_category=false')))

    def test_absent_filters_return_everything(self):
        self.assertEqual(self._slugs(''), ['bare', 'complete'])


class ProductBulkBrandUpdateTests(TestCase):
    """POST /api/v1/products/bulk-update-brand/ (issue #918)."""

    URL = '/api/v1/products/bulk-update-brand/'

    def setUp(self):
        self.client = APIClient()
        User = get_user_model()
        self.staff = User.objects.create_user(
            email='bulkbrand@example.com', username='bulkbrand',
            password='secret123')
        self.staff.user_permissions.add(
            Permission.objects.get(codename='change_product'))
        self.customer = User.objects.create_user(
            email='bulkbrand-c@example.com', username='bulkbrand-c',
            password='secret123')
        self.old = Brand.objects.create(name='Old Brand')
        self.new = Brand.objects.create(name='New Brand')
        self.a = self._product('a', brand=self.old)
        self.b = self._product('b')
        self.c = self._product('c', brand=self.new)
        self.client.force_authenticate(user=self.staff)

    def _product(self, slug, brand=None):
        return Product.objects.create(
            name=slug, slug=slug, current_selling_price='10.00', brand=brand)

    def _post(self, **body):
        return self.client.post(self.URL, body, format='json')

    def test_requires_authentication_and_change_product(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(
            self._post(product_ids=[self.a.id], brand=self.new.id)
            .status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(
            self._post(product_ids=[self.a.id], brand=self.new.id)
            .status_code, status.HTTP_403_FORBIDDEN)
        self.a.refresh_from_db()
        self.assertEqual(self.a.brand, self.old)

    def test_assigns_a_brand_and_reports_unchanged(self):
        response = self._post(
            product_ids=[self.a.id, self.b.id, self.c.id],
            brand=self.new.id)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data
        self.assertEqual(data['updated'], 2)
        self.assertEqual(data['brand'], {'id': self.new.id, 'name': 'New Brand'})
        self.assertEqual(
            [i['id'] for i in data['to_change']], [self.a.id, self.b.id])
        self.assertEqual(
            data['to_change'][0]['current_brand']['name'], 'Old Brand')
        self.assertIsNone(data['to_change'][1]['current_brand'])
        self.assertEqual([i['id'] for i in data['unchanged']], [self.c.id])
        for product in (self.a, self.b, self.c):
            product.refresh_from_db()
            self.assertEqual(product.brand, self.new)
        self.assertEqual(self.a.updated_by, self.staff)

    def test_unchanged_products_are_not_rewritten(self):
        before = Product.objects.get(pk=self.c.pk)
        self._post(product_ids=[self.c.id], brand=self.new.id)
        after = Product.objects.get(pk=self.c.pk)

        self.assertEqual(before.updated_at, after.updated_at)
        self.assertEqual(before.updated_by, after.updated_by)

    def test_null_brand_clears_the_brand(self):
        response = self._post(
            product_ids=[self.a.id, self.b.id], brand=None)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data['brand'])
        self.assertEqual(response.data['updated'], 1)
        self.assertEqual([i['id'] for i in response.data['unchanged']],
                         [self.b.id])
        self.a.refresh_from_db()
        self.assertIsNone(self.a.brand)

    def test_dry_run_changes_nothing(self):
        response = self._post(
            product_ids=[self.a.id, self.b.id], brand=self.new.id,
            dry_run=True)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['dry_run'])
        self.assertEqual(len(response.data['to_change']), 2)
        self.assertEqual(response.data['updated'], 0)
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual(self.a.brand, self.old)
        self.assertIsNone(self.b.brand)

    def test_an_unknown_or_deleted_product_rejects_everything(self):
        self.c.soft_delete()
        for ids in ([self.a.id, 999999], [self.a.id, self.c.id]):
            response = self._post(product_ids=ids, brand=self.new.id)
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST)
        self.a.refresh_from_db()
        self.assertEqual(self.a.brand, self.old)

    def test_an_unknown_or_inactive_brand_is_rejected(self):
        gone = Brand.objects.create(name='Gone Brand')
        gone.soft_delete()
        for brand in (999999, gone.id):
            response = self._post(product_ids=[self.a.id], brand=brand)
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_brand_is_required_and_ids_are_limited(self):
        self.assertEqual(
            self._post(product_ids=[self.a.id]).status_code,
            status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self._post(product_ids=[], brand=None).status_code,
            status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self._post(product_ids=list(range(1, 102)), brand=None)
            .status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_ids_count_once(self):
        response = self._post(
            product_ids=[self.b.id, self.b.id], brand=self.new.id)

        self.assertEqual(response.data['updated'], 1)
        self.assertEqual(len(response.data['to_change']), 1)


class ProductWarrantyTests(TestCase):
    """Product.warranty: short free text (issue #920)."""

    def setUp(self):
        self.client = APIClient()
        User = get_user_model()
        self.staff = User.objects.create_user(
            email='warranty@example.com', username='warranty',
            password='secret123')
        self.staff.user_permissions.add(
            Permission.objects.get(codename='add_product'),
            Permission.objects.get(codename='change_product'))
        self.client.force_authenticate(user=self.staff)
        self.covered = self._product('covered', warranty='1 Year')
        self.bare = self._product('bare')

    def _product(self, slug, **extra):
        return Product.objects.create(
            name=slug, slug=slug, current_selling_price='10.00', **extra)

    def test_empty_by_default(self):
        self.assertEqual(self.bare.warranty, '')

    def test_list_and_detail_return_it_to_anonymous_visitors(self):
        self.client.force_authenticate(user=None)
        listing = self.client.get('/api/v1/products/')
        by_slug = {r['slug']: r for r in listing.data['results']}
        self.assertEqual(by_slug['covered']['warranty'], '1 Year')
        self.assertEqual(by_slug['bare']['warranty'], '')
        detail = self.client.get(f'/api/v1/products/{self.covered.slug}/')
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertEqual(detail.data['warranty'], '1 Year')

    def test_create_accepts_and_trims_it(self):
        response = self.client.post('/api/v1/products/', {
            'name': 'New Item', 'current_selling_price': '5.00',
            'warranty': '  6 Months  ',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['warranty'], '6 Months')

    def test_update_sets_clears_and_leaves_it_alone(self):
        url = f'/api/v1/products/{self.covered.id}/'
        response = self.client.patch(
            url, {'warranty': '2 Years'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.covered.refresh_from_db()
        self.assertEqual(self.covered.warranty, '2 Years')

        # A partial update that leaves it out keeps it.
        self.client.patch(url, {'short_description': 'x'}, format='json')
        self.covered.refresh_from_db()
        self.assertEqual(self.covered.warranty, '2 Years')

        # An empty string clears it.
        self.client.patch(url, {'warranty': ''}, format='json')
        self.covered.refresh_from_db()
        self.assertEqual(self.covered.warranty, '')

    def test_too_long_is_rejected(self):
        response = self.client.patch(
            f'/api/v1/products/{self.covered.id}/',
            {'warranty': 'x' * 101}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_customer_cannot_change_it(self):
        customer = get_user_model().objects.create_user(
            email='warranty-c@example.com', username='warranty-c',
            password='secret123')
        self.client.force_authenticate(user=customer)
        response = self.client.patch(
            f'/api/v1/products/{self.covered.id}/',
            {'warranty': 'Lifetime'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_has_warranty_filter(self):
        def slugs(query):
            response = self.client.get(f'/api/v1/products/?{query}')
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            return [r['slug'] for r in response.data['results']]

        self.assertEqual(slugs('has_warranty=true'), ['covered'])
        self.assertEqual(slugs('has_warranty=false'), ['bare'])
        self.assertEqual(sorted(slugs('')), ['bare', 'covered'])


class ProductBulkWarrantyUpdateTests(TestCase):
    """POST /api/v1/products/bulk-update-warranty/ (issue #922)."""

    URL = '/api/v1/products/bulk-update-warranty/'

    def setUp(self):
        self.client = APIClient()
        User = get_user_model()
        self.staff = User.objects.create_user(
            email='bulkwar@example.com', username='bulkwar',
            password='secret123')
        self.staff.user_permissions.add(
            Permission.objects.get(codename='change_product'))
        self.customer = User.objects.create_user(
            email='bulkwar-c@example.com', username='bulkwar-c',
            password='secret123')
        self.a = self._product('a', warranty='6 Months')
        self.b = self._product('b')
        self.c = self._product('c', warranty='1 Year')
        self.client.force_authenticate(user=self.staff)

    def _product(self, slug, warranty=''):
        return Product.objects.create(
            name=slug, slug=slug, current_selling_price='10.00',
            warranty=warranty)

    def _post(self, **body):
        return self.client.post(self.URL, body, format='json')

    def test_requires_authentication_and_change_product(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(
            self._post(product_ids=[self.a.id], warranty='2 Years')
            .status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(
            self._post(product_ids=[self.a.id], warranty='2 Years')
            .status_code, status.HTTP_403_FORBIDDEN)
        self.a.refresh_from_db()
        self.assertEqual(self.a.warranty, '6 Months')

    def test_sets_a_warranty_and_reports_unchanged(self):
        response = self._post(
            product_ids=[self.a.id, self.b.id, self.c.id],
            warranty='  1 Year  ')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data
        self.assertEqual(data['warranty'], '1 Year')
        self.assertEqual(data['updated'], 2)
        self.assertEqual(
            [i['id'] for i in data['to_change']], [self.a.id, self.b.id])
        self.assertEqual(data['to_change'][0]['current_warranty'], '6 Months')
        self.assertEqual(data['to_change'][1]['current_warranty'], '')
        self.assertEqual([i['id'] for i in data['unchanged']], [self.c.id])
        for product in (self.a, self.b, self.c):
            product.refresh_from_db()
            self.assertEqual(product.warranty, '1 Year')
        self.assertEqual(self.a.updated_by, self.staff)

    def test_unchanged_products_are_not_rewritten(self):
        before = Product.objects.get(pk=self.c.pk)
        self._post(product_ids=[self.c.id], warranty='1 Year')
        after = Product.objects.get(pk=self.c.pk)

        self.assertEqual(before.updated_at, after.updated_at)
        self.assertEqual(before.updated_by, after.updated_by)

    def test_empty_string_clears_the_warranty(self):
        response = self._post(
            product_ids=[self.a.id, self.b.id], warranty='')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated'], 1)
        self.assertEqual(
            [i['id'] for i in response.data['unchanged']], [self.b.id])
        self.a.refresh_from_db()
        self.assertEqual(self.a.warranty, '')

    def test_dry_run_writes_nothing(self):
        response = self._post(
            product_ids=[self.a.id, self.b.id], warranty='2 Years',
            dry_run=True)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['dry_run'])
        self.assertEqual(len(response.data['to_change']), 2)
        self.assertEqual(response.data['updated'], 0)
        self.a.refresh_from_db()
        self.assertEqual(self.a.warranty, '6 Months')

    def test_unknown_or_deleted_product_rejects_everything(self):
        self.c.is_active = False
        self.c.save(update_fields=['is_active'])

        for bad_id in (self.c.id, 999999):
            response = self._post(
                product_ids=[self.a.id, bad_id], warranty='2 Years')
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST)
            self.a.refresh_from_db()
            self.assertEqual(self.a.warranty, '6 Months')

    def test_validation_limits(self):
        self.assertEqual(
            self._post(product_ids=[self.a.id]).status_code,
            status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self._post(product_ids=[self.a.id], warranty='x' * 101)
            .status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self._post(product_ids=[], warranty='1 Year').status_code,
            status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self._post(product_ids=list(range(1, 102)), warranty='1 Year')
            .status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_ids_count_once(self):
        response = self._post(
            product_ids=[self.b.id, self.b.id], warranty='2 Years')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated'], 1)
        self.assertEqual(len(response.data['to_change']), 1)


class BrandOrderingTests(TestCase):
    """`ordering` on the brand list: name, display_order, product_count."""

    def setUp(self):
        self.client = APIClient()
        self.staff = get_user_model().objects.create_user(
            email='brand-ordering-staff@example.com',
            username='brand-ordering-staff', password='secret123',
        )
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_brand'),
            Permission.objects.get(codename='change_brand'),
        )
        self.client.force_authenticate(user=self.staff)
        self.zeta = Brand.objects.create(
            name='Zeta', slug='zeta', display_order=1,
        )
        self.alpha = Brand.objects.create(
            name='Alpha', slug='alpha', display_order=2,
        )
        self.mid = Brand.objects.create(
            name='Mid', slug='mid', display_order=3,
        )
        for index, brand in enumerate([self.mid, self.mid, self.zeta]):
            Product.objects.create(
                name=f'P{index}', slug=f'p{index}',
                current_selling_price='1.00', brand=brand,
            )
        # Not counted: inactive and soft-deleted products.
        off = Product.objects.create(
            name='Off', slug='off', current_selling_price='1.00',
            brand=self.alpha,
        )
        off.is_active = False
        off.save()
        gone = Product.objects.create(
            name='Gone', slug='gone', current_selling_price='1.00',
            brand=self.alpha,
        )
        gone.soft_delete()

    def _names(self, ordering):
        response = self.client.get(f'/api/v1/brands/?ordering={ordering}')
        self.assertEqual(response.status_code, 200)
        return [b['name'] for b in response.data['results']]

    def test_default_is_display_order(self):
        response = self.client.get('/api/v1/brands/')
        self.assertEqual(
            [b['name'] for b in response.data['results']],
            ['Zeta', 'Alpha', 'Mid'],
        )

    def test_name_ascending(self):
        self.assertEqual(self._names('name'), ['Alpha', 'Mid', 'Zeta'])

    def test_product_count_descending_counts_active_products_only(self):
        self.assertEqual(
            self._names('-product_count,name'), ['Mid', 'Zeta', 'Alpha'],
        )

    def test_product_count_ascending(self):
        self.assertEqual(
            self._names('product_count,name'), ['Alpha', 'Zeta', 'Mid'],
        )

    def test_product_count_ordering_does_not_break_other_actions(self):
        detail = self.client.get(
            f'/api/v1/brands/{self.mid.id}/?ordering=-product_count'
        )
        self.assertEqual(detail.status_code, 200)
        update = self.client.patch(
            f'/api/v1/brands/{self.mid.id}/?ordering=-product_count',
            {'description': 'Updated'},
        )
        self.assertEqual(update.status_code, 200)
