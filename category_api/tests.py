from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APITestCase

from blog_api.models import BlogPost
from category_api.models import Category
from product_api.models import Product
from supplier_api.models import Supplier
from user_api.models import User


def grant_category_permissions(user, *codenames):
    """Give ``user`` category model permissions (default add/change/delete).

    Category writes require Django model permissions (issue #835), so
    tests that create, edit or delete categories through the API need
    them.
    """
    codenames = codenames or (
        'add_category', 'change_category', 'delete_category',
    )
    user.user_permissions.add(*Permission.objects.filter(
        content_type__app_label='category_api',
        codename__in=codenames,
    ))


class CategoryApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='category-staff',
            email='category-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        grant_category_permissions(self.user)
        self.client.force_authenticate(user=self.user)

    def test_create_category_allows_null_slug(self):
        response = self.client.post(
            '/api/v1/categories/',
            {
                'name': 'Electronics',
                'description': 'Gadgets and devices',
                'slug': None,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        category = Category.objects.get(pk=response.data['id'])
        self.assertEqual(category.name, 'Electronics')
        self.assertEqual(category.slug, 'electronics')
        self.assertEqual(response.data['slug'], 'electronics')

    def test_summary_returns_category_statistics(self):
        root_in_menu = Category.objects.create(
            name='Electronics',
            show_in_menu=True,
        )
        root_not_in_menu = Category.objects.create(name='Books')
        Category.objects.create(
            name='Phones',
            parent=root_in_menu,
            show_in_menu=True,
        )
        # Inactive categories are still counted; only deleted ones are not.
        Category.objects.create(
            name='Laptops',
            parent=root_in_menu,
            is_active=False,
        )
        deleted_child = Category.objects.create(
            name='Tablets',
            parent=root_not_in_menu,
            show_in_menu=True,
        )
        deleted_child.soft_delete()

        response = self.client.get('/api/v1/categories/summary/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {
            'total_categories': 4,
            'root_categories': 2,
            'sub_categories': 2,
            'menu_categories': 1,
            'sub_menu_categories': 1,
        })

    def test_summary_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.get('/api/v1/categories/summary/')

        self.assertEqual(response.status_code, 401)

    def test_create_category_without_slug_generates_slug(self):
        response = self.client.post(
            '/api/v1/categories/',
            {
                'name': 'Home Appliances',
                'description': 'Kitchen and household goods',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        category = Category.objects.get(pk=response.data['id'])
        self.assertEqual(category.name, 'Home Appliances')
        self.assertEqual(category.slug, 'home-appliances')
        self.assertEqual(response.data['slug'], 'home-appliances')


class CategoryWriteSerializerTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='category-writer',
            email='category-writer@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        grant_category_permissions(self.user)
        self.client.force_authenticate(user=self.user)

    def test_create_uses_create_serializer(self):
        response = self.client.post(
            '/api/v1/categories/',
            {'name': 'Electronics'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertIn('slug', response.data)
        self.assertNotIn('children', response.data)

    def test_update_uses_update_serializer(self):
        category = Category.objects.create(name='Electronics')

        response = self.client.patch(
            f'/api/v1/categories/{category.pk}/',
            {'name': 'Consumer Electronics'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn('slug', response.data)
        self.assertNotIn('children', response.data)

    def test_put_without_slug_keeps_existing_slug(self):
        category = Category.objects.create(name='Electronics')

        response = self.client.put(
            f'/api/v1/categories/{category.pk}/',
            {'name': 'Electronics'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        category.refresh_from_db()
        self.assertEqual(category.slug, 'electronics')

    def test_put_without_parent_keeps_existing_parent(self):
        root = Category.objects.create(name='Root')
        child = Category.objects.create(name='Child', parent=root)

        response = self.client.put(
            f'/api/v1/categories/{child.pk}/',
            {'name': 'Child'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        child.refresh_from_db()
        self.assertEqual(child.parent_id, root.pk)

    def test_blank_slug_on_update_keeps_existing_slug(self):
        category = Category.objects.create(name='Electronics')

        response = self.client.patch(
            f'/api/v1/categories/{category.pk}/',
            {'slug': ''},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        category.refresh_from_db()
        self.assertEqual(category.slug, 'electronics')

    def test_slug_can_still_be_changed_on_update(self):
        category = Category.objects.create(name='Electronics')

        response = self.client.patch(
            f'/api/v1/categories/{category.pk}/',
            {'slug': 'gadgets'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        category.refresh_from_db()
        self.assertEqual(category.slug, 'gadgets')

    def test_parent_can_still_be_cleared_explicitly(self):
        root = Category.objects.create(name='Root')
        child = Category.objects.create(name='Child', parent=root)

        response = self.client.patch(
            f'/api/v1/categories/{child.pk}/',
            {'parent': None},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        child.refresh_from_db()
        self.assertIsNone(child.parent_id)

    def test_category_cannot_be_its_own_parent(self):
        category = Category.objects.create(name='Electronics')

        response = self.client.patch(
            f'/api/v1/categories/{category.pk}/',
            {'parent': category.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('parent', response.data['errors'])
        category.refresh_from_db()
        self.assertIsNone(category.parent_id)

    def test_category_cannot_be_moved_under_its_own_subcategory(self):
        root = Category.objects.create(name='Root')
        child = Category.objects.create(name='Child', parent=root)
        grandchild = Category.objects.create(name='Grandchild', parent=child)

        response = self.client.patch(
            f'/api/v1/categories/{root.pk}/',
            {'parent': grandchild.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('parent', response.data['errors'])
        root.refresh_from_db()
        self.assertIsNone(root.parent_id)

    def test_category_can_be_moved_under_an_unrelated_category(self):
        root = Category.objects.create(name='Root')
        other = Category.objects.create(name='Other')

        response = self.client.patch(
            f'/api/v1/categories/{root.pk}/',
            {'parent': other.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        root.refresh_from_db()
        self.assertEqual(root.parent_id, other.pk)

    def test_soft_deleted_category_is_rejected_as_parent_on_create(self):
        deleted = Category.objects.create(
            name='Archived',
            deleted_at=timezone.now(),
        )

        response = self.client.post(
            '/api/v1/categories/',
            {'name': 'Electronics', 'parent': deleted.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('parent', response.data['errors'])

    def test_soft_deleted_category_is_rejected_as_parent_on_update(self):
        deleted = Category.objects.create(
            name='Archived',
            deleted_at=timezone.now(),
        )
        category = Category.objects.create(name='Electronics')

        response = self.client.patch(
            f'/api/v1/categories/{category.pk}/',
            {'parent': deleted.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('parent', response.data['errors'])


class CategoryMenuPermissionTests(APITestCase):
    """
    `mark-as-menu` and `remove-from-menu` are guarded by the custom
    model permissions `mark_category_as_menu` and
    `remove_category_from_menu`.
    """

    def setUp(self):
        self.user = User.objects.create_user(
            username='menu-staff',
            email='menu-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.category = Category.objects.create(name='Electronics')
        self.content_type = ContentType.objects.get_for_model(Category)

    def _grant(self, codename):
        permission = Permission.objects.get(
            codename=codename,
            content_type=self.content_type,
        )
        self.user.user_permissions.add(permission)
        self.user = User.objects.get(pk=self.user.pk)

    def _mark_as_menu_url(self):
        return f'/api/v1/categories/{self.category.id}/mark-as-menu/'

    def _remove_from_menu_url(self):
        return f'/api/v1/categories/{self.category.id}/remove-from-menu/'

    def test_custom_permissions_exist(self):
        codenames = set(
            Permission.objects.filter(
                content_type=self.content_type,
            ).values_list('codename', flat=True)
        )

        self.assertIn('mark_category_as_menu', codenames)
        self.assertIn('remove_category_from_menu', codenames)

    def test_mark_as_menu_requires_authentication(self):
        response = self.client.post(self._mark_as_menu_url())

        self.assertEqual(response.status_code, 401)

    def test_remove_from_menu_requires_authentication(self):
        response = self.client.post(self._remove_from_menu_url())

        self.assertEqual(response.status_code, 401)

    def test_mark_as_menu_forbidden_without_permission(self):
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self._mark_as_menu_url())

        self.assertEqual(response.status_code, 403)
        self.category.refresh_from_db()
        self.assertFalse(self.category.show_in_menu)

    def test_remove_from_menu_forbidden_without_permission(self):
        self.category.show_in_menu = True
        self.category.save(update_fields=['show_in_menu'])
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self._remove_from_menu_url())

        self.assertEqual(response.status_code, 403)
        self.category.refresh_from_db()
        self.assertTrue(self.category.show_in_menu)

    def test_mark_as_menu_allowed_with_permission(self):
        self._grant('mark_category_as_menu')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self._mark_as_menu_url())

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['show_in_menu'])
        self.category.refresh_from_db()
        self.assertTrue(self.category.show_in_menu)

    def test_remove_from_menu_allowed_with_permission(self):
        self.category.show_in_menu = True
        self.category.save(update_fields=['show_in_menu'])
        self._grant('remove_category_from_menu')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self._remove_from_menu_url())

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['show_in_menu'])
        self.category.refresh_from_db()
        self.assertFalse(self.category.show_in_menu)

    def test_menu_permissions_are_not_interchangeable(self):
        self._grant('mark_category_as_menu')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(self._remove_from_menu_url())

        self.assertEqual(response.status_code, 403)

    def test_superuser_can_manage_menu_visibility(self):
        superuser = User.objects.create_superuser(
            username='menu-admin',
            email='menu-admin@example.com',
            password='test-pass-123',
        )
        self.client.force_authenticate(user=superuser)

        response = self.client.post(self._mark_as_menu_url())

        self.assertEqual(response.status_code, 200)
        self.category.refresh_from_db()
        self.assertTrue(self.category.show_in_menu)

    def test_reads_stay_available_without_category_permissions(self):
        self.client.force_authenticate(user=self.user)
        for url in (
            '/api/v1/categories/summary/',
            '/api/v1/categories/roots/',
            '/api/v1/categories/featured/',
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)


class CategoryWritePermissionTests(APITestCase):
    """
    Every category write needs Django model permissions (issue #835).
    A signed-in user without them, such as a self-registered customer,
    must be refused.
    """

    def setUp(self):
        self.customer = User.objects.create_user(
            username='cat-customer',
            email='cat-customer@example.com',
            password='test-pass-123',
            role='CUSTOMER',
        )
        self.staff = User.objects.create_user(
            username='cat-writer-staff',
            email='cat-writer-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.category = Category.objects.create(
            name='Electronics', slug='electronics',
        )

    def _url(self, suffix=''):
        return f'/api/v1/categories/{self.category.id}/{suffix}'

    def _as(self, user, *codenames):
        if codenames:
            grant_category_permissions(user, *codenames)
        self.client.force_authenticate(user=User.objects.get(pk=user.pk))

    def test_user_without_permissions_is_refused_on_every_write(self):
        self._as(self.customer)
        attempts = [
            ('post', '/api/v1/categories/', {'name': 'Books'}),
            ('patch', self._url(), {'name': 'Renamed'}),
            ('put', self._url(), {'name': 'Renamed'}),
            ('delete', self._url(), None),
            ('post', self._url('reorder/'), {'display_order': 1}),
            ('patch', '/api/v1/categories/featured/reorder/',
             {'ids': [self.category.id]}),
            ('post', self._url('featured-icon/'), {}),
            ('post', '/api/v1/categories/bulk-menu-update/',
             {'ids': [self.category.id], 'show_in_menu': True}),
        ]
        for method, url, payload in attempts:
            response = getattr(self.client, method)(
                url, payload, format='json',
            )
            self.assertEqual(
                response.status_code, 403, f'{method.upper()} {url}',
            )

        self.category.refresh_from_db()
        self.assertEqual(self.category.name, 'Electronics')
        self.assertIsNone(self.category.deleted_at)
        self.assertEqual(Category.objects.count(), 1)

    def test_add_permission_allows_create_only(self):
        self._as(self.staff, 'add_category')
        created = self.client.post(
            '/api/v1/categories/', {'name': 'Books'}, format='json',
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(
            self.client.patch(
                self._url(), {'name': 'x'}, format='json',
            ).status_code, 403,
        )
        self.assertEqual(self.client.delete(self._url()).status_code, 403)

    def test_change_permission_allows_update_and_reorder_only(self):
        self._as(self.staff, 'change_category')
        updated = self.client.patch(
            self._url(), {'name': 'Gadgets'}, format='json',
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(
            self.client.post(
                self._url('reorder/'), {'display_order': 1}, format='json',
            ).status_code, 200,
        )
        self.assertEqual(
            self.client.post(
                '/api/v1/categories/', {'name': 'Books'}, format='json',
            ).status_code, 403,
        )
        self.assertEqual(self.client.delete(self._url()).status_code, 403)

    def test_delete_permission_allows_delete_only(self):
        self._as(self.staff, 'delete_category')
        self.assertEqual(
            self.client.patch(
                self._url(), {'name': 'x'}, format='json',
            ).status_code, 403,
        )
        self.assertEqual(self.client.delete(self._url()).status_code, 204)
        self.category.refresh_from_db()
        self.assertIsNotNone(self.category.deleted_at)

    def test_superuser_can_write(self):
        admin = User.objects.create_superuser(
            username='cat-root',
            email='cat-root@example.com',
            password='test-pass-123',
        )
        self.client.force_authenticate(user=admin)
        self.assertEqual(
            self.client.post(
                '/api/v1/categories/', {'name': 'Books'}, format='json',
            ).status_code, 201,
        )
        self.assertEqual(self.client.delete(self._url()).status_code, 204)

    def test_create_with_show_in_menu_needs_the_mark_permission(self):
        self._as(self.staff, 'add_category')
        refused = self.client.post(
            '/api/v1/categories/',
            {'name': 'Books', 'show_in_menu': True},
            format='json',
        )
        self.assertEqual(refused.status_code, 403)
        self.assertFalse(Category.objects.filter(name='Books').exists())

        self._as(self.staff, 'mark_category_as_menu')
        allowed = self.client.post(
            '/api/v1/categories/',
            {'name': 'Books', 'show_in_menu': True},
            format='json',
        )
        self.assertEqual(allowed.status_code, 201)

    def test_update_changing_show_in_menu_needs_the_menu_permission(self):
        self._as(self.staff, 'change_category')
        # Unchanged value: fine without the menu permission.
        same = self.client.patch(
            self._url(), {'show_in_menu': False}, format='json',
        )
        self.assertEqual(same.status_code, 200)
        # Turning it on needs mark_category_as_menu.
        on = self.client.patch(
            self._url(), {'show_in_menu': True}, format='json',
        )
        self.assertEqual(on.status_code, 403)
        self.category.refresh_from_db()
        self.assertFalse(self.category.show_in_menu)

        self._as(self.staff, 'mark_category_as_menu')
        self.assertEqual(
            self.client.patch(
                self._url(), {'show_in_menu': True}, format='json',
            ).status_code, 200,
        )
        # Turning it off needs remove_category_from_menu, not mark.
        self.assertEqual(
            self.client.patch(
                self._url(), {'show_in_menu': False}, format='json',
            ).status_code, 403,
        )
        self._as(self.staff, 'remove_category_from_menu')
        self.assertEqual(
            self.client.patch(
                self._url(), {'show_in_menu': False}, format='json',
            ).status_code, 200,
        )

    def test_bulk_menu_update_needs_the_direction_specific_permission(self):
        payload_on = {'ids': [self.category.id], 'show_in_menu': True}
        payload_off = {'ids': [self.category.id], 'show_in_menu': False}

        self._as(self.staff, 'change_category')
        self.assertEqual(
            self.client.post(
                '/api/v1/categories/bulk-menu-update/',
                payload_on, format='json',
            ).status_code, 403,
        )

        self._as(self.staff, 'mark_category_as_menu')
        self.assertEqual(
            self.client.post(
                '/api/v1/categories/bulk-menu-update/',
                payload_on, format='json',
            ).status_code, 200,
        )
        # mark does not grant remove.
        self.assertEqual(
            self.client.post(
                '/api/v1/categories/bulk-menu-update/',
                payload_off, format='json',
            ).status_code, 403,
        )


class CategoryPriceRangeTests(APITestCase):
    def setUp(self):
        self.category = Category.objects.create(
            name='Electronics',
            slug='electronics',
        )
        self.child = Category.objects.create(
            name='Phones',
            slug='phones',
            parent=self.category,
        )
        self.other_category = Category.objects.create(
            name='Books',
            slug='books',
        )

    def _create_product(self, name, price, category, **kwargs):
        product = Product.objects.create(
            name=name,
            current_selling_price=price,
            **kwargs,
        )
        product.categories.add(category)
        return product

    def test_returns_min_and_max_price_including_descendants(self):
        self._create_product('Laptop', '10000.00', self.category)
        self._create_product('Cable', '500.00', self.category)
        self._create_product('Phone', '7500.00', self.child)
        self._create_product('Novel', '50.00', self.other_category)

        response = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data,
            {
                'category_id': self.category.id,
                'min_price': '500.00',
                'max_price': '10000.00',
            },
        )

    def test_excludes_inactive_and_deleted_products(self):
        self._create_product('Cable', '500.00', self.category)
        self._create_product(
            'Inactive Laptop',
            '10000.00',
            self.category,
            is_active=False,
        )
        deleted = self._create_product(
            'Deleted Cable',
            '100.00',
            self.category,
        )
        deleted.soft_delete()

        response = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['min_price'], '500.00')
        self.assertEqual(response.data['max_price'], '500.00')

    def test_excludes_upcoming_products(self):
        self._create_product('Cable', '500.00', self.category)
        self._create_product(
            'Upcoming Laptop',
            '10000.00',
            self.category,
            is_upcoming=True,
        )

        response = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['min_price'], '500.00')
        self.assertEqual(response.data['max_price'], '500.00')

    def test_category_without_eligible_products_returns_null_prices(self):
        self._create_product(
            'Inactive Laptop',
            '10000.00',
            self.category,
            is_active=False,
        )

        response = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data,
            {
                'category_id': self.category.id,
                'min_price': None,
                'max_price': None,
            },
        )

    def test_price_range_is_public(self):
        self._create_product('Cable', '500.00', self.category)

        self.client.force_authenticate(user=None)
        response = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['category_id'], self.category.id)

    def test_price_range_lookup_by_id_and_slug(self):
        self._create_product('Cable', '500.00', self.category)

        by_id = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/'
        )
        by_slug = self.client.get(
            f'/api/v1/categories/{self.category.slug}/price-range/'
        )

        self.assertEqual(by_id.status_code, 200)
        self.assertEqual(by_slug.status_code, 200)
        self.assertEqual(by_id.data, by_slug.data)

    def test_price_range_unknown_category_returns_404(self):
        response = self.client.get('/api/v1/categories/999999/price-range/')

        self.assertEqual(response.status_code, 404)

    def test_price_range_ignores_soft_deleted_category(self):
        self._create_product('Cable', '500.00', self.category)
        self.category.soft_delete()

        response = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/'
        )

        self.assertEqual(response.status_code, 404)


class CategoryCountsTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='category-counts-staff',
            email='category-counts-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.client.force_authenticate(user=self.user)
        self.category = Category.objects.create(
            name='Electronics',
            slug='electronics',
        )
        self.other_category = Category.objects.create(
            name='Books',
            slug='books',
        )

    def _create_product(self, name, categories, **kwargs):
        product = Product.objects.create(
            name=name,
            current_selling_price='500.00',
            **kwargs,
        )
        product.categories.add(*categories)
        return product

    def test_counts_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f'/api/v1/categories/counts/?ids={self.category.id}'
        )

        self.assertEqual(response.status_code, 401)

    def test_counts_requires_ids_or_slugs(self):
        response = self.client.get('/api/v1/categories/counts/')

        self.assertEqual(response.status_code, 400)

    def test_counts_returns_product_and_subcategory_counts(self):
        Category.objects.create(name='Phones', parent=self.category)
        Category.objects.create(name='Laptops', parent=self.category)
        self._create_product('Cable', [self.category])
        # A product in two categories must count once in each, never
        # multiply either count (the many-to-many fan-out this endpoint
        # is built to avoid).
        self._create_product(
            'Combo Kit', [self.category, self.other_category],
        )

        response = self.client.get(
            f'/api/v1/categories/counts/'
            f'?ids={self.category.id},{self.other_category.id}'
        )

        self.assertEqual(response.status_code, 200)
        by_id = {row['id']: row for row in response.data}
        self.assertEqual(
            by_id[self.category.id]['product_count'], 2,
        )
        self.assertEqual(
            by_id[self.category.id]['subcategory_count'], 2,
        )
        self.assertEqual(
            by_id[self.other_category.id]['product_count'], 1,
        )
        self.assertEqual(
            by_id[self.other_category.id]['subcategory_count'], 0,
        )

    def test_counts_excludes_inactive_and_deleted_products(self):
        self._create_product('Cable', [self.category])
        self._create_product(
            'Inactive Laptop', [self.category], is_active=False,
        )
        deleted = self._create_product('Deleted Cable', [self.category])
        deleted.soft_delete()

        response = self.client.get(
            f'/api/v1/categories/counts/?ids={self.category.id}'
        )

        self.assertEqual(response.data[0]['product_count'], 1)

    def test_counts_excludes_deleted_subcategories_only(self):
        Category.objects.create(name='Phones', parent=self.category)
        inactive_child = Category.objects.create(
            name='Laptops', parent=self.category, is_active=False,
        )
        deleted_child = Category.objects.create(
            name='Tablets', parent=self.category,
        )
        deleted_child.soft_delete()

        response = self.client.get(
            f'/api/v1/categories/counts/?ids={self.category.id}'
        )

        # Matches has_children's semantics: a soft-deleted child never
        # counts, but an inactive (not deleted) one still does.
        self.assertIsNotNone(inactive_child.pk)
        self.assertEqual(response.data[0]['subcategory_count'], 2)

    def test_counts_unknown_id_is_silently_dropped(self):
        response = self.client.get(
            f'/api/v1/categories/counts/?ids={self.category.id},999999'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['id'], self.category.id)

    def test_counts_by_slug(self):
        self._create_product('Cable', [self.category])

        response = self.client.get(
            f'/api/v1/categories/counts/?slugs={self.category.slug}'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['product_count'], 1)

    def test_counts_category_with_nothing_returns_zeros(self):
        response = self.client.get(
            f'/api/v1/categories/counts/?ids={self.other_category.id}'
        )

        self.assertEqual(
            response.data[0],
            {
                'id': self.other_category.id,
                'product_count': 0,
                'subcategory_count': 0,
            },
        )


class CategoryNavigationCacheTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='category-cache-staff',
            email='category-cache-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        grant_category_permissions(self.user)
        self.client.force_authenticate(user=self.user)
        self.addCleanup(cache.clear)

    def test_roots_response_is_cached_until_invalidated(self):
        category = Category.objects.create(name='Electronics')

        first_response = self.client.get('/api/v1/categories/roots/')
        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(
            [item['name'] for item in first_response.data['results']],
            ['Electronics'],
        )

        # Bypass the API so the view's cache invalidation never runs,
        # proving the second call is served from the cache.
        Category.objects.filter(pk=category.pk).update(name='Renamed')

        cached_response = self.client.get('/api/v1/categories/roots/')
        self.assertEqual(
            [item['name'] for item in cached_response.data['results']],
            ['Electronics'],
        )

        # An API write invalidates the cache, so the next call is fresh.
        self.client.patch(
            f'/api/v1/categories/{category.id}/',
            {'description': 'Updated via API'},
            format='json',
        )

        fresh_response = self.client.get('/api/v1/categories/roots/')
        self.assertEqual(
            [item['name'] for item in fresh_response.data['results']],
            ['Renamed'],
        )

    def test_roots_cache_key_varies_by_query_params(self):
        Category.objects.create(name='Electronics', show_in_menu=True)
        Category.objects.create(name='Books', show_in_menu=False)

        menu_response = self.client.get(
            '/api/v1/categories/roots/?is_menu=true'
        )
        not_menu_response = self.client.get(
            '/api/v1/categories/roots/?is_menu=false'
        )

        self.assertEqual(
            [item['name'] for item in menu_response.data['results']],
            ['Electronics'],
        )
        self.assertEqual(
            [item['name'] for item in not_menu_response.data['results']],
            ['Books'],
        )

    def test_children_cache_invalidated_on_create(self):
        parent = Category.objects.create(name='Electronics')

        empty_response = self.client.get(
            f'/api/v1/categories/children/?ids={parent.id}'
        )
        self.assertEqual(empty_response.data, [])

        create_response = self.client.post(
            '/api/v1/categories/',
            {'name': 'Phones', 'parent': parent.id},
            format='json',
        )
        self.assertEqual(create_response.status_code, 201)

        updated_response = self.client.get(
            f'/api/v1/categories/children/?ids={parent.id}'
        )
        self.assertEqual(
            [item['name'] for item in updated_response.data],
            ['Phones'],
        )

    def test_children_cache_invalidated_on_delete(self):
        parent = Category.objects.create(name='Electronics')
        child = Category.objects.create(name='Phones', parent=parent)

        populated_response = self.client.get(
            f'/api/v1/categories/children/?ids={parent.id}'
        )
        self.assertEqual(
            [item['name'] for item in populated_response.data],
            ['Phones'],
        )

        delete_response = self.client.delete(
            f'/api/v1/categories/{child.id}/'
        )
        self.assertEqual(delete_response.status_code, 204)

        empty_response = self.client.get(
            f'/api/v1/categories/children/?ids={parent.id}'
        )
        self.assertEqual(empty_response.data, [])


class CategoryDeleteGuardTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='category-delete-staff',
            email='category-delete-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        grant_category_permissions(self.user)
        self.client.force_authenticate(user=self.user)
        self.category = Category.objects.create(
            name='Electronics',
            slug='electronics',
        )

    def test_delete_is_blocked_while_a_supplier_uses_the_category(self):
        supplier = Supplier.objects.create(name='Acme Supply')
        supplier.categories.add(self.category)

        response = self.client.delete(
            f'/api/v1/categories/{self.category.id}/'
        )
        self.category.refresh_from_db()

        self.assertEqual(response.status_code, 400)
        self.assertIn('suppliers', response.data['errors'])
        self.assertIsNone(self.category.deleted_at)

    def test_delete_succeeds_once_the_supplier_detaches(self):
        supplier = Supplier.objects.create(name='Acme Supply')
        supplier.categories.add(self.category)
        supplier.categories.remove(self.category)

        response = self.client.delete(
            f'/api/v1/categories/{self.category.id}/'
        )
        self.category.refresh_from_db()

        self.assertEqual(response.status_code, 204)
        self.assertIsNotNone(self.category.deleted_at)


class CategoryListFilterTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='category-filter-staff',
            email='category-filter-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.client.force_authenticate(user=self.user)

        self.empty = Category.objects.create(name='Empty', slug='empty')
        self.linked = Category.objects.create(name='Linked', slug='linked')
        Category.objects.create(
            name='Child', slug='child', parent=self.linked,
        )

        product = Product.objects.create(
            name='Filter Product',
            current_selling_price='0.00',
        )
        product.categories.add(self.linked)

        post = BlogPost.objects.create(
            title='Filter Post',
            slug='filter-post',
            content='body',
            author=self.user,
        )
        post.categories.add(self.linked)

        supplier = Supplier.objects.create(name='Filter Supplier')
        supplier.categories.add(self.linked)

    @staticmethod
    def _names(response):
        rows = response.data.get('results', response.data)
        return sorted(item['name'] for item in rows)

    def test_no_subcategory_filter(self):
        response = self.client.get(
            '/api/v1/categories/', {'no_subcategory': 'true'}
        )
        self.assertEqual(
            self._names(response), ['Child', 'Empty'],
        )

        response = self.client.get(
            '/api/v1/categories/', {'no_subcategory': 'false'}
        )
        self.assertEqual(self._names(response), ['Linked'])

    def test_no_product_filter(self):
        response = self.client.get(
            '/api/v1/categories/', {'no_product': 'true'}
        )
        self.assertEqual(
            self._names(response), ['Child', 'Empty'],
        )

        response = self.client.get(
            '/api/v1/categories/', {'no_product': 'false'}
        )
        self.assertEqual(self._names(response), ['Linked'])

    def test_no_blog_post_filter(self):
        response = self.client.get(
            '/api/v1/categories/', {'no_blog_post': 'true'}
        )
        self.assertEqual(
            self._names(response), ['Child', 'Empty'],
        )

        response = self.client.get(
            '/api/v1/categories/', {'no_blog_post': 'false'}
        )
        self.assertEqual(self._names(response), ['Linked'])

    def test_no_supplier_filter(self):
        response = self.client.get(
            '/api/v1/categories/', {'no_supplier': 'true'}
        )
        self.assertEqual(
            self._names(response), ['Child', 'Empty'],
        )

        response = self.client.get(
            '/api/v1/categories/', {'no_supplier': 'false'}
        )
        self.assertEqual(self._names(response), ['Linked'])

    def test_filter_queries_do_not_grow_with_row_count(self):
        with CaptureQueriesContext(connection) as small:
            self.client.get(
                '/api/v1/categories/', {'no_product': 'true'}
            )

        for index in range(4):
            category = Category.objects.create(
                name=f'Extra {index}',
                slug=f'extra-{index}',
            )
            product = Product.objects.create(
                name=f'Extra Product {index}',
                current_selling_price='0.00',
            )
            product.categories.add(category)

        with CaptureQueriesContext(connection) as large:
            self.client.get(
                '/api/v1/categories/', {'no_product': 'true'}
            )

        self.assertEqual(len(small), len(large))


class CategorySlugUniquenessTests(APITestCase):
    """Slugs are unique across all categories, ignoring case (#657)."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='slug-admin',
            email='slug-admin@example.com',
            password='test-pass-123',
        )
        self.client.force_authenticate(user=self.user)
        self.desktop = Category.objects.create(name='Desktop', slug='desktop')
        self.laptop = Category.objects.create(name='Laptop', slug='laptop')
        self.hp = Category.objects.create(
            name='HP', slug='hp', parent=self.desktop,
        )

    def _create(self, payload):
        return self.client.post(
            '/api/v1/categories/', payload, format='json',
        )

    def test_create_rejects_slug_used_under_another_parent(self):
        response = self._create(
            {'name': 'HP', 'slug': 'hp', 'parent': self.laptop.pk},
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('slug', response.data['errors'])

    def test_create_rejects_a_case_variant_of_a_taken_slug(self):
        response = self._create(
            {'name': 'HP', 'slug': 'HP', 'parent': self.laptop.pk},
        )

        self.assertEqual(response.status_code, 400)

    def test_create_rejects_a_second_top_level_category_with_the_slug(self):
        self.assertEqual(self._create({'name': 'Root', 'slug': 'root'})
                         .status_code, 201)

        response = self._create({'name': 'Root Two', 'slug': 'root'})

        self.assertEqual(response.status_code, 400)

    def test_create_rejects_a_slug_held_by_a_deleted_category(self):
        self.hp.soft_delete()

        response = self._create({'name': 'HP', 'slug': 'hp'})

        self.assertEqual(response.status_code, 400)

    def test_create_lowercases_the_slug(self):
        response = self._create({'name': 'Apple', 'slug': 'Apple-Mac'})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['slug'], 'apple-mac')

    def test_generated_slug_is_unique_across_parents(self):
        response = self._create({'name': 'HP', 'parent': self.laptop.pk})

        self.assertEqual(response.status_code, 201)
        self.assertNotEqual(response.data['slug'], 'hp')
        self.assertTrue(response.data['slug'].startswith('hp-'))

    def test_update_rejects_a_slug_used_by_another_category(self):
        response = self.client.patch(
            f'/api/v1/categories/{self.laptop.pk}/',
            {'slug': 'HP'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.laptop.refresh_from_db()
        self.assertEqual(self.laptop.slug, 'laptop')

    def test_update_accepts_the_category_own_slug(self):
        response = self.client.patch(
            f'/api/v1/categories/{self.hp.pk}/',
            {'slug': 'hp', 'name': 'HP Desktop'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)

    def test_mark_as_menu_by_slug_finds_the_one_category(self):
        response = self.client.post('/api/v1/categories/hp/mark-as-menu/')

        self.assertEqual(response.status_code, 200)
        self.hp.refresh_from_db()
        self.assertTrue(self.hp.show_in_menu)


class RenameDuplicateCategorySlugsMigrationTests(TestCase):
    """The 0013 rename plan for existing duplicate slugs (#657)."""

    @staticmethod
    def _plan(rows):
        import importlib

        module = importlib.import_module(
            'category_api.migrations.0013_rename_duplicate_category_slugs'
        )
        return module.plan_slug_renames(rows)

    @staticmethod
    def _row(pk, slug, parent_id=None, name='Name'):
        return {'id': pk, 'name': name, 'slug': slug, 'parent_id': parent_id}

    def test_oldest_keeps_slug_and_later_gets_parent_prefix(self):
        rows = [
            self._row(1, 'desktop'),
            self._row(2, 'server'),
            self._row(3, 'ram', parent_id=1),
            self._row(4, 'ram', parent_id=2),
        ]

        self.assertEqual(self._plan(rows), [(4, 'ram', 'server-ram')])

    def test_top_level_duplicate_gets_a_number(self):
        rows = [
            self._row(1, 'desktop'),
            self._row(2, 'ram', parent_id=1),
            self._row(3, 'ram'),
        ]

        self.assertEqual(self._plan(rows), [(3, 'ram', 'ram-2')])

    def test_taken_prefixed_slug_gets_a_number(self):
        rows = [
            self._row(1, 'server'),
            self._row(2, 'server-ram', parent_id=1),
            self._row(3, 'ram'),
            self._row(4, 'ram', parent_id=1),
        ]

        self.assertEqual(self._plan(rows), [(4, 'ram', 'server-ram-2')])

    def test_case_variants_are_duplicates(self):
        rows = [self._row(1, 'hp'), self._row(2, 'HP')]

        self.assertEqual(self._plan(rows), [(2, 'HP', 'hp-2')])

    def test_blank_slugs_are_rebuilt_from_the_name(self):
        rows = [
            self._row(1, '', name='Gaming Mouse'),
            self._row(2, '', name='Gaming Mouse'),
        ]

        self.assertEqual(
            self._plan(rows),
            [(1, '', 'gaming-mouse'), (2, '', 'gaming-mouse-2')],
        )

    def test_unique_slugs_are_left_alone(self):
        rows = [self._row(1, 'desktop'), self._row(2, 'ram', parent_id=1)]

        self.assertEqual(self._plan(rows), [])
