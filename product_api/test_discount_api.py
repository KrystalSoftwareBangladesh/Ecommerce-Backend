import datetime
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APITestCase

from category_api.models import Category
from product_api.models import DiscountType, Product
from user_api.models import User

D = Decimal
PRODUCTS = '/api/v1/products/'
RAW_FIELDS = ('discount_type', 'discount_value', 'discount_starts_at')


def make_user(name, *codenames):
    user = User.objects.create_user(
        username=name, email=f'{name}@example.com', password='x-pass-123',
    )
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(
            content_type__app_label='product_api', codename=codename,
        ))
    return User.objects.get(pk=user.pk)


def make_product(name, price='1000.00', **kwargs):
    return Product.objects.create(
        name=name, current_selling_price=D(price), **kwargs,
    )


def detail(product):
    return f'{PRODUCTS}{product.id}/'


def discount_url(product):
    return f'{PRODUCTS}{product.id}/discount/'


BODY = {'discount_type': 'PERCENTAGE', 'discount_value': '10'}


class SetDiscountTests(APITestCase):
    def setUp(self):
        self.setter = make_user('setter', 'set_product_discount')
        self.editor = make_user('editor', 'change_product', 'view_product')
        self.product = make_product('Gadget')

    def test_a_permitted_user_sets_a_permanent_discount(self):
        self.client.force_authenticate(self.setter)

        response = self.client.put(
            discount_url(self.product), BODY, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['effective_price'], D('900.00'))
        self.assertEqual(response.data['current_selling_price'], D('1000.00'))
        self.assertEqual(response.data['discount_percent'], 10)
        self.assertTrue(response.data['is_on_sale'])
        self.assertEqual(response.data['discount_type'], 'PERCENTAGE')
        self.product.refresh_from_db()
        self.assertEqual(self.product.discount_value, D('10.00'))
        self.assertIsNone(self.product.discount_ends_at)

    def test_it_sets_a_scheduled_discount_and_replaces_an_existing_one(self):
        self.client.force_authenticate(self.setter)
        start = timezone.now() + datetime.timedelta(days=1)
        end = start + datetime.timedelta(days=2)

        self.client.put(discount_url(self.product), BODY, format='json')
        response = self.client.put(discount_url(self.product), {
            'discount_type': 'FLAT', 'discount_value': '250',
            'starts_at': start.isoformat(), 'ends_at': end.isoformat(),
        }, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.discount_type, DiscountType.FLAT)
        self.assertEqual(self.product.discount_ends_at, end)
        self.assertFalse(response.data['is_on_sale'])  # starts tomorrow

    def test_only_the_discount_permission_can_set_or_remove_one(self):
        for user in (self.editor, make_user('nobody')):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.put(
                discount_url(self.product), BODY, format='json',
            ).status_code, 403)
            self.assertEqual(
                self.client.delete(discount_url(self.product)).status_code,
                403,
            )
        self.client.force_authenticate(None)
        self.assertEqual(self.client.put(
            discount_url(self.product), BODY, format='json',
        ).status_code, 401)

    def test_remove_clears_the_discount(self):
        self.client.force_authenticate(self.setter)
        self.client.put(discount_url(self.product), BODY, format='json')

        response = self.client.delete(discount_url(self.product))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['is_on_sale'])
        self.product.refresh_from_db()
        self.assertIsNone(self.product.discount_type)
        self.assertIsNone(self.product.discount_value)

    def test_invalid_discounts_are_refused(self):
        self.client.force_authenticate(self.setter)
        now = timezone.now()
        later = (now + datetime.timedelta(hours=1)).isoformat()
        cases = [
            {'discount_type': 'PERCENTAGE', 'discount_value': '100'},
            {'discount_type': 'PERCENTAGE', 'discount_value': '0'},
            {'discount_type': 'FLAT', 'discount_value': '1000'},
            {'discount_type': 'FLAT', 'discount_value': '1500'},
            {'discount_type': 'FLAT', 'discount_value': '-5'},
            {'discount_type': 'BOGUS', 'discount_value': '5'},
            {**BODY, 'ends_at': later},  # one date only
            {**BODY, 'starts_at': later, 'ends_at': now.isoformat()},
        ]
        for body in cases:
            response = self.client.put(
                discount_url(self.product), body, format='json')
            self.assertEqual(response.status_code, 400, body)
        self.product.refresh_from_db()
        self.assertIsNone(self.product.discount_type)

    def test_upcoming_and_out_of_stock_products_cannot_be_discounted(self):
        self.client.force_authenticate(self.setter)
        for flag in ('is_upcoming', 'is_out_of_stock'):
            product = make_product(f'Flag {flag}', **{flag: True})
            response = self.client.put(
                discount_url(product), BODY, format='json')
            self.assertEqual(response.status_code, 400, flag)

    def test_the_normal_product_update_cannot_set_a_discount(self):
        user = make_user('both', 'change_product', 'set_product_discount')
        self.client.force_authenticate(user)

        response = self.client.patch(
            detail(self.product), {**BODY, 'name': 'Renamed'}, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, 'Renamed')
        self.assertIsNone(self.product.discount_type)


class DiscountVisibilityTests(APITestCase):
    def setUp(self):
        now = timezone.now()
        hour = datetime.timedelta(hours=1)
        self.live = make_product(
            'Live', discount_type='PERCENTAGE', discount_value=D('20'),
            discount_starts_at=now - hour, discount_ends_at=now + hour,
        )
        self.secret = make_product(
            'Secret', discount_type='FLAT', discount_value=D('100'),
            discount_starts_at=now + hour, discount_ends_at=now + 2 * hour,
        )
        self.upcoming = make_product(
            'Soon', discount_type='FLAT', discount_value=D('100'),
            is_upcoming=True,
        )
        self.setter = make_user('setter', 'set_product_discount')

    def test_the_public_detail_has_computed_prices_and_no_raw_settings(self):
        response = self.client.get(detail(self.live))

        self.assertEqual(response.status_code, 200)
        for field in RAW_FIELDS:
            self.assertNotIn(field, response.data)
        self.assertEqual(response.data['effective_price'], D('800.00'))
        self.assertEqual(response.data['discount_percent'], 20)
        self.assertTrue(response.data['is_on_sale'])
        self.assertEqual(
            response.data['discount_ends_at'],
            self.live.discount_ends_at.isoformat().replace('+00:00', 'Z'),
        )

    def test_a_scheduled_discount_is_not_revealed_before_it_starts(self):
        response = self.client.get(detail(self.secret))

        self.assertEqual(response.data['effective_price'], D('1000.00'))
        self.assertFalse(response.data['is_on_sale'])
        self.assertIsNone(response.data['discount_ends_at'])
        self.assertIsNone(response.data['discount_percent'])
        for field in RAW_FIELDS:
            self.assertNotIn(field, response.data)

    def test_a_permitted_user_sees_the_raw_settings(self):
        self.client.force_authenticate(self.setter)

        response = self.client.get(detail(self.secret))

        self.assertEqual(response.data['discount_type'], 'FLAT')
        self.assertEqual(response.data['discount_value'], '100.00')
        self.assertIsNotNone(response.data['discount_starts_at'])

    def test_an_upcoming_products_derived_prices_stay_hidden(self):
        response = self.client.get(detail(self.upcoming))

        self.assertIsNone(response.data['current_selling_price'])
        self.assertIsNone(response.data['effective_price'])
        self.assertIsNone(response.data['discount_percent'])
        self.assertFalse(response.data['is_on_sale'])

    def test_the_list_carries_the_computed_prices(self):
        response = self.client.get(PRODUCTS)

        by_name = {p['name']: p for p in response.data['results']}
        self.assertEqual(by_name['Live']['effective_price'], D('800.00'))
        self.assertEqual(
            by_name['Live']['current_selling_price'], D('1000.00'))
        self.assertTrue(by_name['Live']['is_on_sale'])
        self.assertFalse(by_name['Secret']['is_on_sale'])

    def test_on_sale_filter(self):
        on = self.client.get(f'{PRODUCTS}?on_sale=true')
        off = self.client.get(f'{PRODUCTS}?on_sale=false')

        self.assertEqual([p['name'] for p in on.data['results']], ['Live'])
        self.assertEqual(
            sorted(p['name'] for p in off.data['results']),
            ['Secret', 'Soon'],
        )


class DiscountSortAndRangeTests(APITestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Cat', slug='cat')
        self.cheap = make_product('Cheap', price='700.00')
        self.deal = make_product(
            'Deal', price='1000.00', discount_type='PERCENTAGE',
            discount_value=D('50'),
        )
        for product in (self.cheap, self.deal):
            product.categories.add(self.category)

    def names(self, ordering):
        response = self.client.get(f'{PRODUCTS}?ordering={ordering}')
        return [p['name'] for p in response.data['results']]

    def test_price_sorting_uses_the_effective_price(self):
        self.assertEqual(self.names('price_low'), ['Deal', 'Cheap'])
        self.assertEqual(self.names('price_high'), ['Cheap', 'Deal'])

    def test_the_category_price_range_uses_the_effective_price(self):
        response = self.client.get(
            f'/api/v1/categories/{self.category.id}/price-range/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(D(str(response.data['min_price'])), D('500.00'))
        self.assertEqual(D(str(response.data['max_price'])), D('700.00'))


class BulkDiscountTests(APITestCase):
    def setUp(self):
        self.setter = make_user('setter', 'set_product_discount')
        self.client.force_authenticate(self.setter)
        self.a = make_product('A')
        self.b = make_product('B')
        self.upcoming = make_product('Soon', is_upcoming=True)

    def post(self, path, body):
        return self.client.post(
            f'{PRODUCTS}{path}/', body, format='json')

    def test_it_sets_the_discount_on_every_product(self):
        response = self.post('bulk-set-discount', {
            **BODY, 'product_ids': [self.a.id, self.b.id]})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['updated'], 2)
        for product in (self.a, self.b):
            product.refresh_from_db()
            self.assertEqual(product.discount_value, D('10.00'))

    def test_one_blocked_product_changes_nothing(self):
        response = self.post('bulk-set-discount', {
            **BODY,
            'product_ids': [self.a.id, self.upcoming.id, self.b.id]})

        self.assertEqual(response.status_code, 400)
        blocked = response.data['errors']['blocked']
        self.assertEqual(
            [(b['id'], b['reason']) for b in blocked],
            [(self.upcoming.id, 'UPCOMING')],
        )
        self.a.refresh_from_db()
        self.assertIsNone(self.a.discount_type)

    def test_dry_run_reports_without_writing_or_failing(self):
        response = self.post('bulk-set-discount', {
            **BODY, 'dry_run': True,
            'product_ids': [self.a.id, self.upcoming.id]})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['to_change']), 1)
        self.assertEqual(response.data['blocked'][0]['reason'], 'UPCOMING')
        self.assertEqual(response.data['updated'], 0)
        self.a.refresh_from_db()
        self.assertIsNone(self.a.discount_type)

    def test_a_flat_amount_not_below_a_price_blocks_the_request(self):
        cheap = make_product('Cheap', price='50.00')

        response = self.post('bulk-set-discount', {
            'discount_type': 'FLAT', 'discount_value': '60',
            'product_ids': [self.a.id, cheap.id]})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data['errors']['blocked'][0]['reason'],
            'AMOUNT_NOT_BELOW_PRICE',
        )

    def test_unknown_ids_and_oversized_requests_are_refused(self):
        self.assertEqual(self.post('bulk-set-discount', {
            **BODY, 'product_ids': [self.a.id, 999999]}).status_code, 400)
        self.assertEqual(self.post('bulk-set-discount', {
            **BODY, 'product_ids': list(range(1, 102))}).status_code, 400)

    def test_bulk_remove_clears_only_products_that_have_one(self):
        self.post('bulk-set-discount', {**BODY, 'product_ids': [self.a.id]})

        response = self.post('bulk-remove-discount', {
            'product_ids': [self.a.id, self.b.id]})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['updated'], 1)
        self.assertEqual(
            [i['id'] for i in response.data['unchanged']], [self.b.id])
        self.a.refresh_from_db()
        self.assertIsNone(self.a.discount_type)

    def test_bulk_endpoints_need_the_discount_permission(self):
        self.client.force_authenticate(make_user('editor', 'change_product'))

        self.assertEqual(self.post('bulk-set-discount', {
            **BODY, 'product_ids': [self.a.id]}).status_code, 403)
        self.assertEqual(self.post('bulk-remove-discount', {
            'product_ids': [self.a.id]}).status_code, 403)
