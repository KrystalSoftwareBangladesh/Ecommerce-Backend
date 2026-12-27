from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APITestCase

from campaign_api.constants import SelectionKind
from campaign_api.models import Campaign, CampaignProduct, CampaignSelection
from campaign_api.tests.helpers import (
    HOUR, make_brand, make_campaign, make_category, make_live,
    make_product,
)
from campaign_api.tests.test_api import URL, iso, make_user

ALL = (
    'view_campaign', 'add_campaign', 'change_campaign', 'delete_campaign',
    'publish_campaign', 'cancel_campaign',
)


class PatchSelectionTests(APITestCase):
    """A PATCH skips nested defaults, so plain picks must still work."""

    def setUp(self):
        self.client.force_authenticate(make_user('admin', *ALL))
        self.campaign = make_campaign()

    def patch(self, selections):
        return self.client.patch(
            f'{URL}{self.campaign.pk}/', {'selections': selections},
            format='json')

    def test_plain_product_category_and_brand_picks(self):
        product = make_product('P')
        category = make_category()
        brand = make_brand()
        response = self.patch([
            {'kind': 'PRODUCT', 'product': product.pk},
            {'kind': 'CATEGORY', 'category': category.pk},
            {'kind': 'BRAND', 'brand': brand.pk},
            {'kind': 'EXCLUDE_PRODUCT', 'product': make_product('X').pk},
        ])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['selections']), 4)
        self.assertEqual(response.data['left_out'], [])

    def test_a_pick_without_a_kind_is_a_400_not_a_500(self):
        response = self.patch([{'product': make_product('P').pk}])
        self.assertEqual(response.status_code, 400)


class DateEditTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(make_user('admin', *ALL))
        self.now = timezone.now()

    def patch(self, campaign, **data):
        return self.client.patch(
            f'{URL}{campaign.pk}/', data, format='json')

    def test_dates_with_selections_refuse_a_clash_instead_of_dropping(self):
        shared = make_product('Shared')
        other = make_campaign(
            name='Other', products=[shared], start=self.now + 5 * HOUR,
            end=self.now + 8 * HOUR)
        self.client.post(f'{URL}{other.pk}/publish/')
        mine = make_campaign(
            name='Mine', products=[shared], start=self.now + HOUR,
            end=self.now + 2 * HOUR)
        self.client.post(f'{URL}{mine.pk}/publish/')
        response = self.patch(
            mine, start_at=iso(self.now + 6 * HOUR),
            end_at=iso(self.now + 7 * HOUR),
            selections=[{'kind': 'PRODUCT', 'product': shared.pk}])
        self.assertEqual(response.status_code, 400)
        self.assertTrue(CampaignProduct.objects.filter(
            campaign=mine, product=shared).exists())

    def test_a_selection_edit_reports_products_left_out(self):
        shared = make_product('Shared')
        free = make_product('Free')
        other = make_campaign(
            name='Other', products=[shared], start=self.now + HOUR,
            end=self.now + 3 * HOUR)
        self.client.post(f'{URL}{other.pk}/publish/')
        mine = make_campaign(
            name='Mine', products=[free], start=self.now + HOUR,
            end=self.now + 2 * HOUR)
        self.client.post(f'{URL}{mine.pk}/publish/')
        response = self.patch(mine, selections=[
            {'kind': 'PRODUCT', 'product': shared.pk},
            {'kind': 'PRODUCT', 'product': free.pk}])
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            [row['product_name'] for row in response.data['left_out']],
            ['Shared'])

    def test_a_date_only_edit_never_re_resolves_the_selection(self):
        category = make_category()
        first = make_product('First')
        first.categories.add(category)
        live = make_live([], name='Live')
        CampaignSelection.objects.create(
            campaign=live, kind=SelectionKind.CATEGORY, category=category)
        CampaignProduct.objects.create(campaign=live, product=first)
        newcomer = make_product('Newcomer')
        newcomer.categories.add(category)
        response = self.patch(live, end_at=iso(live.end_at + HOUR))
        self.assertEqual(response.status_code, 200, response.data)
        ids = set(CampaignProduct.objects.filter(
            campaign=live).values_list('product_id', flat=True))
        self.assertEqual(ids, {first.pk})


class PublishFlagTests(APITestCase):
    def test_start_now_false_as_text_does_not_go_live(self):
        self.client.force_authenticate(make_user('admin', *ALL))
        now = timezone.now()
        campaign = make_campaign(
            products=[make_product()], start=now + HOUR, end=now + 2 * HOUR)
        response = self.client.post(
            f'{URL}{campaign.pk}/publish/', {'start_now': 'false'},
            format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['campaign']['phase'], 'SCHEDULED')
        bad = make_campaign(name='Bad', products=[make_product('b')],
                            start=now + HOUR, end=now + 2 * HOUR)
        self.assertEqual(self.client.post(
            f'{URL}{bad.pk}/publish/', {'start_now': 'maybe'},
            format='json').status_code, 400)


class AdminSiteTests(APITestCase):
    def test_the_admin_cannot_change_state_or_stored_products(self):
        from django.contrib import admin
        from django.contrib.admin.sites import site
        from django.test import RequestFactory
        from campaign_api.models import Campaign as C
        request = RequestFactory().get('/')
        request.user = make_user('root')
        request.user.is_superuser = True
        campaign_admin = site._registry[C]
        self.assertFalse(campaign_admin.has_add_permission(request))
        self.assertFalse(campaign_admin.has_delete_permission(request))
        for field in ('state', 'start_at', 'end_at', 'discount_value'):
            self.assertIn(field, campaign_admin.readonly_fields)
        product_admin = site._registry[CampaignProduct]
        self.assertFalse(product_admin.has_add_permission(request))
        self.assertFalse(product_admin.has_change_permission(request))
        published = make_live([make_product()])
        inline = campaign_admin.inlines[0](C, admin.site)
        self.assertFalse(inline.has_add_permission(request, published))
        self.assertTrue(inline.has_add_permission(
            request, make_campaign(name='D')))


class QueryCountTests(APITestCase):
    def test_cart_listing_has_a_constant_query_count(self):
        from EcommerceBackend.core.choices import CartStatus
        from cart_api.models import Cart, CartItem
        user = make_user('shopper')
        self.client.force_authenticate(user)
        cart = Cart.objects.create(
            created_by=user, updated_by=user, status=CartStatus.ACTIVE)

        def add(n):
            for i in range(n):
                product = make_product(f'c{n}-{i}')
                make_live([product], name=f'S{n}-{i}')
                CartItem.objects.create(cart=cart, product=product,
                                        quantity=1)
        add(2)
        self.client.get('/api/v1/cart/items/')  # warm one-off caches
        with CaptureQueriesContext(connection) as small:
            first = self.client.get('/api/v1/cart/items/')
        self.assertEqual(first.status_code, 200)
        add(6)
        with CaptureQueriesContext(connection) as large:
            second = self.client.get('/api/v1/cart/items/')
        self.assertEqual(len(small), len(large))
        self.assertEqual(Campaign.objects.count(), 8)
        self.assertEqual(len(second.data['results'] if isinstance(
            second.data, dict) else second.data), 8)
