import decimal
import io

from django.conf import settings
from django.contrib.auth.models import Permission
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from banner_api.models import Banner, BannerPlacement
from banner_api.services.banner import get_available_banners
from campaign_api.constants import CampaignState
from campaign_api.models import Campaign
from campaign_api.tests.helpers import (
    D, HOUR, make_campaign, make_live, make_product,
)
from campaign_api.tests.test_api import make_user
from category_api.models import Category
from category_api.services.category import get_category_price_range
from cms_api.services import cache as cms_cache
from cms_api.services import delete_page, publish_page
from cms_api.tests import factories
from checkout_api import tests as checkout_tests
from sale_api.models import SaleItem
from rest_framework.exceptions import ValidationError

CMS_CACHES = {
    **settings.CACHES,
    'cms': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
}
PAGES = '/api/v1/cms/public/pages/'


def make_banner(title='B'):
    placement = (
        BannerPlacement.objects.first()
        or BannerPlacement.objects.create(name='Home')
    )
    return Banner.objects.create(
        placement=placement, title=title, image='banners/x.png')


class BannerVisibilityTests(APITestCase):
    def test_an_unlinked_banner_is_unaffected(self):
        banner = make_banner()
        self.assertEqual(list(get_available_banners()), [banner])

    def test_a_banner_shows_only_while_its_campaign_is_live(self):
        banner = make_banner()
        live = make_live([make_product()])
        live.banners.add(banner)
        self.assertEqual(list(get_available_banners()), [banner])
        Campaign.objects.filter(pk=live.pk).update(
            state=CampaignState.CANCELLED)
        self.assertEqual(list(get_available_banners()), [])

    def test_a_draft_and_a_scheduled_campaign_hide_their_banner(self):
        banner = make_banner()
        draft = make_campaign()
        draft.banners.add(banner)
        self.assertEqual(list(get_available_banners()), [])
        draft.start_at = timezone.now() + HOUR
        draft.end_at = timezone.now() + 2 * HOUR
        draft.state = CampaignState.PUBLISHED
        draft.save()
        self.assertEqual(list(get_available_banners()), [])

    def test_a_banner_in_a_live_and_a_draft_campaign_shows_once(self):
        banner = make_banner()
        live = make_live([make_product()])
        draft = make_campaign(name='Draft Copy')
        live.banners.add(banner)
        draft.banners.add(banner)
        self.assertEqual(list(get_available_banners()), [banner])

    def test_a_deleted_campaign_no_longer_hides_a_banner(self):
        banner = make_banner()
        draft = make_campaign()
        draft.banners.add(banner)
        draft.is_active = False
        draft.save()
        self.assertEqual(list(get_available_banners()), [banner])

    def test_the_banner_is_not_deleted_when_the_campaign_ends(self):
        banner = make_banner()
        live = make_live([make_product()])
        live.banners.add(banner)
        Campaign.objects.filter(pk=live.pk).update(
            end_at=timezone.now() - HOUR / 2, start_at=timezone.now() - HOUR)
        self.assertEqual(list(get_available_banners()), [])
        banner.refresh_from_db()
        self.assertTrue(banner.is_active)


@override_settings(CACHES=CMS_CACHES)
class CmsPageVisibilityTests(APITestCase):
    def setUp(self):
        cms_cache._cache().clear()
        self.owner = factories.user('cms-owner')
        self.page = factories.page(self.owner, slug='eid-page')
        with self.captureOnCommitCallbacks(execute=True):
            publish_page(page=self.page, user=self.owner)

    def get(self):
        return self.client.get(PAGES, {'path': self.page.url_path})

    def listed(self):
        return [r['id'] for r in self.client.get(PAGES).data]

    def test_an_unlinked_page_is_unaffected(self):
        self.assertEqual(self.get().status_code, 200)

    def test_a_page_linked_to_a_non_live_campaign_is_hidden(self):
        make_campaign(cms_page=self.page)
        self.assertEqual(self.get().status_code, 404)
        self.assertNotIn(self.page.pk, self.listed())
        self.assertEqual(
            self.client.get(PAGES, {'slug': 'eid-page'}).status_code, 404)

    def test_the_clock_changes_visibility_even_with_a_warm_cache(self):
        now = timezone.now()
        campaign = make_campaign(
            cms_page=self.page, start=now + HOUR, end=now + 2 * HOUR,
            state=CampaignState.PUBLISHED)
        self.assertEqual(self.get().status_code, 404)
        # Warm the caches while hidden, then go live with no
        # invalidation at all: the check runs after the cache read.
        Campaign.objects.filter(pk=campaign.pk).update(
            start_at=now - HOUR)
        self.assertEqual(self.get().status_code, 200)
        self.assertIn(self.page.pk, self.listed())
        self.assertEqual(self.get().status_code, 200)
        Campaign.objects.filter(pk=campaign.pk).update(
            end_at=now - HOUR / 2)
        self.assertEqual(self.get().status_code, 404)
        self.assertNotIn(self.page.pk, self.listed())

    def test_the_sitemap_and_navigation_follow_the_campaign(self):
        menu = factories.navigation_menu(user=self.owner)
        factories.navigation_item(menu, label='Eid', page=self.page)
        factories.navigation_item(menu, label='Other')
        nav = f'/api/v1/cms/public/navigation/{menu.key}/'
        campaign = make_campaign(cms_page=self.page)
        sitemap = '/api/v1/cms/public/sitemap/'
        self.assertEqual(
            [n['label'] for n in self.client.get(nav).data], ['Other'])
        self.assertNotIn(
            self.page.pk, [r['id'] for r in self.client.get(sitemap).data])
        now = timezone.now()
        Campaign.objects.filter(pk=campaign.pk).update(
            state=CampaignState.PUBLISHED, start_at=now - HOUR,
            end_at=now + HOUR)
        self.assertEqual(
            [n['label'] for n in self.client.get(nav).data],
            ['Eid', 'Other'])
        self.assertIn(
            self.page.pk, [r['id'] for r in self.client.get(sitemap).data])

    def test_a_page_linked_to_a_campaign_cannot_be_deleted(self):
        campaign = make_campaign(cms_page=self.page)
        with self.assertRaises(ValidationError) as caught:
            delete_page(page=self.page, user=self.owner, acknowledge=True)
        self.assertEqual(
            str(caught.exception.detail['dependencies'][0]['object_id']),
            str(campaign.pk))

    def test_deleting_the_draft_campaign_unlinks_the_page(self):
        from campaign_api.services.campaign import delete_campaign
        campaign = make_campaign(cms_page=self.page)
        delete_campaign(campaign=campaign, user=self.owner)
        campaign.refresh_from_db()
        self.assertIsNone(campaign.cms_page)
        delete_page(page=self.page, user=self.owner, acknowledge=True)

    def test_the_campaign_page_is_in_the_public_campaign_payload(self):
        now = timezone.now()
        campaign = make_campaign(
            name='Eid', cms_page=self.page, start=now - HOUR,
            end=now + HOUR, state=CampaignState.PUBLISHED)
        data = self.client.get(
            f'/api/v1/campaigns/public/{campaign.slug}/').data
        self.assertEqual(data['cms_page']['slug'], 'eid-page')
        self.assertEqual(data['cms_page']['path'], self.page.url_path)


class CategoryRangeTests(APITestCase):
    def test_the_price_range_uses_the_campaign_price(self):
        category = Category.objects.create(name='C', slug='c')
        product = make_product('A', price='1000.00')
        product.categories.add(category)
        make_live([product], value='50')
        result = get_category_price_range(category)
        self.assertEqual(
            (result['min_price'], result['max_price']),
            (D('500.00'), D('500.00')))


class OrderTests(checkout_tests.OrderCreationTestBase):
    """An order copies the campaign onto the line, and shows it."""

    def confirm(self, key):
        return self.client.post('/api/v1/checkout/confirm/', {
            'shipping_address_id': self.address.id,
            'shipping_method_id': self.method.id,
            'idempotency_key': key,
        }, format='json')

    def test_a_campaign_line_keeps_the_name_price_and_original(self):
        campaign = make_live([self.product], name='Flash', value='20')
        response = self.confirm('camp-1')
        self.assertEqual(response.status_code, 201, response.data)
        line = SaleItem.objects.get(sale_id=response.data['id'])
        self.assertEqual(line.unit_price, decimal.Decimal('400.00'))
        self.assertEqual(
            line.original_unit_price, decimal.Decimal('500.00'))
        self.assertEqual(line.campaign_id, campaign.pk)
        self.assertEqual(line.campaign_name, 'Flash')
        self.assertEqual(
            response.data['items'][0]['campaign_name'], 'Flash')

    def test_renaming_or_ending_the_campaign_never_changes_the_order(self):
        campaign = make_live([self.product], name='Flash')
        sale_id = self.confirm('camp-2').data['id']
        Campaign.objects.filter(pk=campaign.pk).update(
            name='Renamed', state=CampaignState.CANCELLED)
        line = SaleItem.objects.get(sale_id=sale_id)
        self.assertEqual(line.campaign_name, 'Flash')
        detail = self.client.get(f'/api/v1/orders/{sale_id}/')
        self.assertEqual(detail.data['items'][0]['campaign_name'], 'Flash')

    def test_a_product_discount_line_has_no_campaign(self):
        self.product.discount_type = 'FLAT'
        self.product.discount_value = decimal.Decimal('100')
        self.product.save()
        sale_id = self.confirm('camp-3').data['id']
        line = SaleItem.objects.get(sale_id=sale_id)
        self.assertEqual(line.unit_price, decimal.Decimal('400.00'))
        self.assertEqual(line.campaign_name, '')
        self.assertIsNone(line.campaign_id)

    def test_validate_and_order_totals_agree(self):
        make_live([self.product], value='20')
        validated = self.client.post('/api/v1/checkout/validate/', {
            'shipping_address_id': self.address.id,
            'shipping_method_id': self.method.id,
        }, format='json')
        self.assertEqual(validated.status_code, 200, validated.data)
        order = self.confirm('camp-4')
        self.assertEqual(
            str(validated.data['pricing']['subtotal']),
            str(order.data['pricing']['subtotal']))
        self.assertEqual(
            decimal.Decimal(str(order.data['pricing']['subtotal'])),
            decimal.Decimal('800.00'))

    def test_the_invoice_prints_the_campaign_name(self):
        from pypdf import PdfReader
        make_live([self.product], name='Flash Sale')
        sale_id = self.confirm('camp-5').data['id']
        staff = make_user('viewer')
        staff.user_permissions.add(Permission.objects.get(
            content_type__app_label='sale_api', codename='view_sale'))
        self.client.force_authenticate(
            type(staff).objects.get(pk=staff.pk))
        response = self.client.get(f'/api/v1/sales/{sale_id}/invoice/')
        self.assertEqual(response.status_code, 200)
        text = '\n'.join(
            p.extract_text()
            for p in PdfReader(io.BytesIO(response.content)).pages)
        self.assertIn('Campaign: Flash Sale', text)
        self.assertIn('was BDT 500.00', text)

    def test_the_packing_slip_and_tracking_do_not_print_it(self):
        from pypdf import PdfReader
        make_live([self.product], name='Flash Sale')
        sale_id = self.confirm('camp-6').data['id']
        sale = SaleItem.objects.get(sale_id=sale_id).sale
        staff = make_user('packer')
        staff.user_permissions.add(Permission.objects.get(
            content_type__app_label='sale_api', codename='view_sale'))
        self.client.force_authenticate(type(staff).objects.get(pk=staff.pk))
        slip = self.client.get(f'/api/v1/sales/{sale_id}/packing-slip/')
        text = '\n'.join(
            p.extract_text()
            for p in PdfReader(io.BytesIO(slip.content)).pages)
        self.assertNotIn('Flash Sale', text)
        self.client.force_authenticate(None)
        track = self.client.get(f'/api/v1/sales/track/{sale.invoice_number}/')
        self.assertEqual(track.status_code, 200)
        self.assertNotIn('Flash Sale', str(track.data))
        self.assertNotIn('campaign', str(track.data))

    def test_the_cart_subtotal_uses_the_campaign_price(self):
        from cart_api.services.cart import get_cart_subtotal
        make_live([self.product], value='20')
        self.assertEqual(
            get_cart_subtotal(self.cart), decimal.Decimal('800.00'))


class CampaignProductListTests(APITestCase):
    def test_the_list_shows_only_products_the_campaign_discounts(self):
        # A flat amount that would not lower the price, and a product
        # without a price, are stored for the campaign but never discounted.
        discounted = make_product('Pricey', price='1000.00')
        too_cheap = make_product('Cheap', price='400.00')
        unpriced = make_product('Free', price='0.00')
        campaign = make_live(
            [discounted, too_cheap, unpriced], rule='FLAT', value='500',
        )
        response = self.client.get(
            '/api/v1/products/', {'campaign': campaign.slug})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['name'] for item in response.data['results']], ['Pricey'])
        self.assertEqual(response.data['count'], 1)
