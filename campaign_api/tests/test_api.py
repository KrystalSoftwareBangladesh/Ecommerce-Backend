import datetime

from django.contrib.auth.models import Permission
from django.utils import timezone
from rest_framework.test import APITestCase

from campaign_api.constants import CampaignState
from campaign_api.models import Campaign, CampaignProduct
from campaign_api.tests.helpers import (
    D, HOUR, make_brand, make_campaign, make_category, make_live,
    make_product,
)
from product_api.models import Product
from user_api.models import User

URL = '/api/v1/campaigns/'
PUBLIC = '/api/v1/campaigns/public/'


def make_user(name, *codenames):
    user = User.objects.create_user(
        username=name, email=f'{name}@example.com', password='x-pass-123',
    )
    for codename in codenames:
        user.user_permissions.add(Permission.objects.get(
            content_type__app_label='campaign_api', codename=codename,
        ))
    return User.objects.get(pk=user.pk)


def body(**extra):
    data = {
        'name': 'Eid Sale', 'discount_type': 'PERCENTAGE',
        'discount_value': '10',
    }
    data.update(extra)
    return data


def iso(moment):
    return moment.isoformat()


class AccessTests(APITestCase):
    def test_a_signed_in_customer_cannot_use_the_admin_api(self):
        customer = make_user('customer')
        self.client.force_authenticate(customer)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(
            self.client.post(URL, body(), format='json').status_code, 403)

    def test_anonymous_is_refused(self):
        self.assertEqual(self.client.get(URL).status_code, 401)

    def test_publish_and_cancel_need_their_own_permission(self):
        editor = make_user(
            'editor', 'view_campaign', 'add_campaign', 'change_campaign')
        campaign = make_campaign()
        self.client.force_authenticate(editor)
        for action in ('publish', 'refresh-products', 'cancel'):
            response = self.client.post(f'{URL}{campaign.pk}/{action}/')
            self.assertEqual(response.status_code, 403, action)

    def test_cancel_permission_does_not_give_publish(self):
        user = make_user('canceller', 'view_campaign', 'cancel_campaign')
        campaign = make_campaign()
        self.client.force_authenticate(user)
        self.assertEqual(
            self.client.post(f'{URL}{campaign.pk}/publish/').status_code,
            403)


class CrudTests(APITestCase):
    def setUp(self):
        self.admin = make_user(
            'admin', 'view_campaign', 'add_campaign', 'change_campaign',
            'delete_campaign', 'publish_campaign', 'cancel_campaign')
        self.client.force_authenticate(self.admin)
        self.product = make_product('Widget')

    def test_create_is_always_a_draft(self):
        response = self.client.post(URL, body(
            state='PUBLISHED',
            selections=[{'kind': 'PRODUCT', 'product': self.product.pk}],
        ), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['state'], 'DRAFT')
        self.assertEqual(response.data['phase'], 'DRAFT')
        self.assertEqual(response.data['slug'], 'eid-sale')
        self.assertEqual(len(response.data['selections']), 1)

    def test_slugs_are_lowercase_unique_and_not_reserved(self):
        first = self.client.post(URL, body(slug='Spring'), format='json')
        self.assertEqual(first.data['slug'], 'spring')
        dup = self.client.post(
            URL, body(name='Other', slug='SPRING'), format='json')
        self.assertEqual(dup.status_code, 400)
        reserved = self.client.post(
            URL, body(name='Live', slug='live'), format='json')
        self.assertEqual(reserved.status_code, 400)
        auto = self.client.post(URL, body(name='Live'), format='json')
        self.assertEqual(auto.data['slug'], 'live-campaign')

    def test_rule_limits(self):
        for kind, value in (('PERCENTAGE', '100'), ('PERCENTAGE', '0'),
                            ('FLAT', '0'), ('FLAT', '-5')):
            response = self.client.post(URL, body(
                discount_type=kind, discount_value=value), format='json')
            self.assertEqual(response.status_code, 400, (kind, value))

    def test_end_must_be_after_start(self):
        now = timezone.now()
        response = self.client.post(URL, body(
            start_at=iso(now + HOUR), end_at=iso(now)), format='json')
        self.assertEqual(response.status_code, 400)

    def test_an_override_needs_both_parts_and_a_product(self):
        bad = self.client.post(URL, body(selections=[{
            'kind': 'PRODUCT', 'product': self.product.pk,
            'override_type': 'FLAT'}]), format='json')
        self.assertEqual(bad.status_code, 400)
        on_category = self.client.post(URL, body(selections=[{
            'kind': 'CATEGORY', 'category': make_category().pk,
            'override_type': 'FLAT', 'override_value': '5'}]),
            format='json')
        self.assertEqual(on_category.status_code, 400)
        ok = self.client.post(URL, body(selections=[{
            'kind': 'PRODUCT', 'product': self.product.pk,
            'override_type': 'FLAT', 'override_value': '50'}]),
            format='json')
        self.assertEqual(ok.status_code, 201, ok.data)

    def test_the_list_filters_by_phase(self):
        now = timezone.now()
        make_campaign(name='Draft')
        make_live([self.product], name='Live')
        make_campaign(name='Later', start=now + HOUR, end=now + 2 * HOUR,
                      state=CampaignState.PUBLISHED)
        make_campaign(name='Over', start=now - 3 * HOUR, end=now - HOUR,
                      state=CampaignState.PUBLISHED)
        make_campaign(name='Cancelled', state=CampaignState.CANCELLED)
        for phase, name in (('DRAFT', 'Draft'), ('LIVE', 'Live'),
                            ('SCHEDULED', 'Later'), ('ENDED', 'Over'),
                            ('CANCELLED', 'Cancelled')):
            results = self.client.get(URL, {'phase': phase}).data
            names = [row['name'] for row in results['results']]
            self.assertEqual(names, [name], phase)

    def test_only_a_draft_can_be_deleted(self):
        draft = make_campaign(name='Draft')
        self.assertEqual(
            self.client.delete(f'{URL}{draft.pk}/').status_code, 204)
        draft.refresh_from_db()
        self.assertFalse(draft.is_active)
        self.assertEqual(self.client.get(f'{URL}{draft.pk}/').status_code,
                         404)
        live = make_live([self.product])
        self.assertEqual(
            self.client.delete(f'{URL}{live.pk}/').status_code, 400)

    def test_put_is_not_allowed(self):
        draft = make_campaign()
        self.assertEqual(
            self.client.put(f'{URL}{draft.pk}/', body(),
                            format='json').status_code, 405)

    def test_clone_copies_rule_selection_and_links_without_dates(self):
        now = timezone.now()
        campaign = make_campaign(
            products=[self.product], start=now, end=now + HOUR,
            state=CampaignState.PUBLISHED)
        response = self.client.post(f'{URL}{campaign.pk}/clone/')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['state'], 'DRAFT')
        self.assertIsNone(response.data['start_at'])
        self.assertEqual(response.data['name'], 'Eid Sale (copy)')
        self.assertEqual(len(response.data['selections']), 1)


class PreviewAndPublishTests(APITestCase):
    def setUp(self):
        self.admin = make_user(
            'admin', 'view_campaign', 'add_campaign', 'change_campaign',
            'delete_campaign', 'publish_campaign', 'cancel_campaign')
        self.client.force_authenticate(self.admin)
        self.now = timezone.now()

    def draft(self, products, **kwargs):
        return make_campaign(
            products=products, start=self.now + HOUR,
            end=self.now + 3 * HOUR, **kwargs)

    def test_preview_reports_skipped_products_with_reasons(self):
        ok = make_product('Ok')
        upcoming = make_product('Upcoming', is_upcoming=True)
        oos = make_product('Oos', is_out_of_stock=True)
        cheap = make_product('Cheap', price='100.00')
        campaign = self.draft([ok, upcoming, oos, cheap], rule='FLAT',
                              value='150')
        response = self.client.post(f'{URL}{campaign.pk}/preview/')
        self.assertEqual(response.status_code, 200)
        reasons = {row['product_name']: row['reason']
                   for row in response.data['skipped']}
        self.assertEqual(reasons, {
            'Upcoming': 'UPCOMING', 'Oos': 'OUT_OF_STOCK',
            'Cheap': 'AMOUNT_NOT_BELOW_PRICE'})
        self.assertEqual(response.data['matched_count'], 4)
        self.assertEqual(response.data['discounted_count'], 1)
        self.assertEqual(CampaignProduct.objects.count(), 0)

    def test_preview_resolves_categories_brands_and_excludes(self):
        parent = make_category('Phones')
        child = make_category('Android', parent=parent)
        brand = make_brand('Acme')
        a = make_product('A')
        a.categories.add(child)
        make_product('B', brand=brand)
        c = make_product('C')
        c.categories.add(parent)
        make_product('Other')
        campaign = make_campaign(start=self.now + HOUR,
                                 end=self.now + 2 * HOUR)
        from campaign_api.constants import SelectionKind
        from campaign_api.models import CampaignSelection
        for kwargs in (
            {'kind': SelectionKind.CATEGORY, 'category': parent},
            {'kind': SelectionKind.BRAND, 'brand': brand},
            {'kind': SelectionKind.EXCLUDE_PRODUCT, 'product': c},
        ):
            CampaignSelection.objects.create(campaign=campaign, **kwargs)
        data = self.client.post(f'{URL}{campaign.pk}/preview/').data
        self.assertEqual(data['matched_count'], 2)

    def test_publish_stores_products_and_reserves_them(self):
        product = make_product()
        campaign = self.draft([product])
        response = self.client.post(f'{URL}{campaign.pk}/publish/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['campaign']['phase'], 'SCHEDULED')
        self.assertEqual(response.data['product_count'], 1)
        self.assertTrue(CampaignProduct.objects.filter(
            campaign=campaign, product=product).exists())

    def test_publish_needs_dates_unless_start_now(self):
        product = make_product()
        campaign = make_campaign(products=[product])
        self.assertEqual(
            self.client.post(f'{URL}{campaign.pk}/publish/').status_code,
            400)
        campaign.end_at = self.now + 2 * HOUR
        campaign.save()
        response = self.client.post(
            f'{URL}{campaign.pk}/publish/', {'start_now': True},
            format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['campaign']['phase'], 'LIVE')

    def test_the_missing_dates_message_names_what_is_missing(self):
        campaign = make_campaign(products=[make_product()])
        response = self.client.post(f'{URL}{campaign.pk}/publish/')
        self.assertEqual(response.status_code, 400)
        text = str(response.data)
        self.assertIn('a start and an end', text)
        self.assertIn('Start now', text)
        self.assertNotIn('start_now', text)
        campaign.start_at = self.now + HOUR
        campaign.save()
        text = str(self.client.post(f'{URL}{campaign.pk}/publish/').data)
        self.assertIn('an end', text)
        self.assertNotIn('a start', text)

    def test_publish_refuses_a_past_end_and_a_campaign_with_nothing(self):
        product = make_product(is_upcoming=True)
        campaign = self.draft([product])
        response = self.client.post(f'{URL}{campaign.pk}/publish/')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CampaignProduct.objects.count(), 0)
        past = make_campaign(
            name='Past', products=[make_product('x')],
            start=self.now - 3 * HOUR, end=self.now - HOUR)
        self.assertEqual(
            self.client.post(f'{URL}{past.pk}/publish/').status_code, 400)

    def test_a_published_campaign_cannot_be_published_again(self):
        campaign = self.draft([make_product()])
        self.client.post(f'{URL}{campaign.pk}/publish/')
        self.assertEqual(
            self.client.post(f'{URL}{campaign.pk}/publish/').status_code,
            400)

    def test_overlapping_products_are_left_out_and_reported(self):
        shared = make_product('Shared')
        own = make_product('Own')
        first = self.draft([shared], name='First')
        self.client.post(f'{URL}{first.pk}/publish/')
        second = self.draft([shared, own], name='Second')
        preview = self.client.post(f'{URL}{second.pk}/preview/').data
        self.assertEqual(preview['skipped'][0]['reason'],
                         'IN_OTHER_CAMPAIGN')
        self.assertEqual(preview['skipped'][0]['campaign_name'], 'First')
        response = self.client.post(f'{URL}{second.pk}/publish/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['product_count'], 1)
        self.assertEqual(response.data['left_out'][0]['product_name'],
                         'Shared')
        self.assertFalse(CampaignProduct.objects.filter(
            campaign=second, product=shared).exists())

    def test_campaigns_with_different_dates_can_share_a_product(self):
        shared = make_product('Shared')
        first = self.draft([shared], name='First')
        self.client.post(f'{URL}{first.pk}/publish/')
        later = make_campaign(
            name='Later', products=[shared], start=self.now + 3 * HOUR,
            end=self.now + 5 * HOUR)
        response = self.client.post(f'{URL}{later.pk}/publish/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['left_out'], [])

    def test_a_cancelled_campaign_releases_its_products(self):
        shared = make_product('Shared')
        first = self.draft([shared], name='First')
        self.client.post(f'{URL}{first.pk}/publish/')
        self.assertEqual(
            self.client.post(f'{URL}{first.pk}/cancel/').status_code, 200)
        second = self.draft([shared], name='Second')
        response = self.client.post(f'{URL}{second.pk}/publish/')
        self.assertEqual(response.data['left_out'], [])

    def test_cancel_only_applies_to_scheduled_or_live(self):
        draft = make_campaign()
        self.assertEqual(
            self.client.post(f'{URL}{draft.pk}/cancel/').status_code, 400)
        live = make_live([make_product()])
        response = self.client.post(f'{URL}{live.pk}/cancel/')
        self.assertEqual(response.data['phase'], 'CANCELLED')
        self.assertEqual(
            self.client.post(f'{URL}{live.pk}/cancel/').status_code, 400)

    def test_cancel_ends_the_campaign_price_at_once(self):
        product = make_product()
        live = make_live([product])
        self.assertEqual(
            self.client.get(f'/api/v1/products/{product.pk}/')
            .data['effective_price'], D('900.00'))
        self.client.post(f'{URL}{live.pk}/cancel/')
        self.assertEqual(
            self.client.get(f'/api/v1/products/{product.pk}/')
            .data['effective_price'], D('1000.00'))

    def test_refresh_adds_new_matches_and_drops_removed_ones(self):
        category = make_category()
        first = make_product('First')
        first.categories.add(category)
        from campaign_api.constants import SelectionKind
        from campaign_api.models import CampaignSelection
        campaign = make_campaign(start=self.now + HOUR,
                                 end=self.now + 2 * HOUR)
        CampaignSelection.objects.create(
            campaign=campaign, kind=SelectionKind.CATEGORY,
            category=category)
        self.client.post(f'{URL}{campaign.pk}/publish/')
        second = make_product('Second')
        second.categories.add(category)
        first.categories.remove(category)
        response = self.client.post(f'{URL}{campaign.pk}/refresh-products/')
        self.assertEqual(response.status_code, 200, response.data)
        ids = set(CampaignProduct.objects.filter(
            campaign=campaign).values_list('product_id', flat=True))
        self.assertEqual(ids, {second.pk})

    def test_refresh_is_refused_for_a_draft(self):
        draft = make_campaign()
        self.assertEqual(
            self.client.post(
                f'{URL}{draft.pk}/refresh-products/').status_code, 400)


class UpdateRulesTests(APITestCase):
    def setUp(self):
        self.admin = make_user(
            'admin', 'view_campaign', 'add_campaign', 'change_campaign',
            'publish_campaign')
        self.client.force_authenticate(self.admin)
        self.now = timezone.now()

    def patch(self, campaign, **data):
        return self.client.patch(
            f'{URL}{campaign.pk}/', data, format='json')

    def test_a_draft_is_fully_editable(self):
        campaign = make_campaign()
        response = self.patch(campaign, name='New', discount_value='25')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['name'], 'New')

    def test_a_live_campaign_locks_the_rule_and_selection(self):
        live = make_live([make_product()])
        for field, value in (('discount_value', '50'),
                             ('discount_type', 'FLAT'),
                             ('selections', [])):
            self.assertEqual(
                self.patch(live, **{field: value}).status_code, 400, field)
        ok = self.patch(live, name='Renamed', note='n')
        self.assertEqual(ok.status_code, 200, ok.data)

    def test_a_live_campaign_can_extend_its_end_without_a_clash(self):
        product = make_product()
        live = make_live([product])
        new_end = live.end_at + 2 * HOUR
        response = self.patch(live, end_at=iso(new_end))
        self.assertEqual(response.status_code, 200, response.data)
        live.refresh_from_db()
        self.assertEqual(live.end_at, new_end)

    def test_extending_the_end_into_another_campaign_is_refused(self):
        product = make_product()
        live = make_live([product])
        other = make_campaign(
            name='Next', products=[product], start=live.end_at + HOUR,
            end=live.end_at + 2 * HOUR)
        self.client.post(f'{URL}{other.pk}/publish/')
        response = self.patch(live, end_at=iso(live.end_at + 3 * HOUR))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data['errors']['conflicts'][0]['campaign_name'],
            'Next')
        live.refresh_from_db()
        self.assertLess(live.end_at, other.start_at)

    def test_rescheduling_into_a_clash_is_refused(self):
        product = make_product()
        make_live([product], name='Now')
        later = make_campaign(
            name='Later', products=[product],
            start=self.now + 5 * HOUR, end=self.now + 6 * HOUR)
        self.client.post(f'{URL}{later.pk}/publish/')
        response = self.patch(
            later, start_at=iso(self.now + 30 * datetime.timedelta(
                minutes=1)), end_at=iso(self.now + 7 * HOUR))
        self.assertEqual(response.status_code, 400)
        self.assertIn('conflicts', response.data['errors'])
        later.refresh_from_db()
        self.assertGreater(later.start_at, self.now + 4 * HOUR)

    def test_editing_a_scheduled_selection_rebuilds_the_list(self):
        keep = make_product('Keep')
        added = make_product('Added')
        campaign = make_campaign(
            products=[keep], start=self.now + HOUR, end=self.now + 2 * HOUR)
        self.client.post(f'{URL}{campaign.pk}/publish/')
        response = self.patch(campaign, selections=[
            {'kind': 'PRODUCT', 'product': added.pk,
             'override_type': 'FLAT', 'override_value': '100'}])
        self.assertEqual(response.status_code, 200, response.data)
        rows = CampaignProduct.objects.filter(campaign=campaign)
        self.assertEqual([r.product_id for r in rows], [added.pk])
        self.assertEqual(rows[0].override_value, D('100.00'))

    def test_an_ended_or_cancelled_campaign_is_read_only(self):
        ended = make_campaign(
            name='Ended', start=self.now - 3 * HOUR, end=self.now - HOUR,
            state=CampaignState.PUBLISHED)
        cancelled = make_campaign(
            name='Cancelled', state=CampaignState.CANCELLED)
        for campaign in (ended, cancelled):
            self.assertEqual(
                self.patch(campaign, name='x').status_code, 400)

    def _finished_with_links(self, state=CampaignState.CANCELLED):
        from campaign_api.tests.test_integration import make_banner
        keep, drop = make_banner('Keep'), make_banner('Drop')
        campaign = make_campaign(name=f'Done {state}', state=state)
        campaign.banners.set([keep, drop])
        return campaign, keep, drop

    def test_a_finished_campaign_can_lose_banners(self):
        for state, dates in (
            (CampaignState.CANCELLED, {}),
            (CampaignState.PUBLISHED, {
                'start': self.now - 3 * HOUR, 'end': self.now - HOUR}),
        ):
            campaign, keep, drop = self._finished_with_links(state)
            if dates:
                campaign.start_at, campaign.end_at = (
                    dates['start'], dates['end'])
                campaign.save()
            response = self.patch(campaign, banners=[keep.pk])
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(
                list(campaign.banners.values_list('pk', flat=True)),
                [keep.pk])
            self.assertEqual(
                self.patch(campaign, banners=[]).status_code, 200)
            self.assertEqual(campaign.banners.count(), 0)

    def test_a_deleted_banner_is_not_listed_and_the_wording_is_right(self):
        campaign, keep, drop = self._finished_with_links()
        drop.soft_delete()
        shown = self.client.get(f'{URL}{campaign.pk}/').data['banners']
        self.assertEqual([b['id'] for b in shown], [keep.pk])
        text = str(self.patch(campaign, name='x').data)
        self.assertIn('A cancelled campaign', text)
        ended = make_campaign(
            name='Ended', start=self.now - 3 * HOUR, end=self.now - HOUR,
            state=CampaignState.PUBLISHED)
        self.assertIn(
            'An ended campaign', str(self.patch(ended, name='x').data))

    def test_a_finished_campaign_cannot_gain_a_banner_or_change_more(self):
        from campaign_api.tests.test_integration import make_banner
        campaign, keep, drop = self._finished_with_links()
        other = make_banner('Other')
        self.assertEqual(
            self.patch(campaign, banners=[keep.pk, other.pk]).status_code,
            400)
        self.assertEqual(
            self.patch(campaign, banners=[keep.pk], name='x').status_code,
            400)
        self.assertEqual(self.patch(campaign).status_code, 400)
        self.assertEqual(campaign.banners.count(), 2)
        campaign.refresh_from_db()
        self.assertEqual(campaign.name, 'Done CANCELLED')

    def test_a_finished_campaign_can_drop_its_page_but_not_get_one(self):
        from cms_api.tests import factories
        owner = factories.user('page-owner')
        page = factories.page(owner, slug='old-sale')
        other = factories.page(owner, slug='new-sale')
        campaign = make_campaign(
            name='Done', state=CampaignState.CANCELLED, cms_page=page)
        self.assertEqual(
            self.patch(campaign, cms_page=other.pk).status_code, 400)
        response = self.patch(campaign, cms_page=None)
        self.assertEqual(response.status_code, 200, response.data)
        campaign.refresh_from_db()
        self.assertIsNone(campaign.cms_page)
        self.assertEqual(
            self.patch(campaign, cms_page=page.pk).status_code, 400)

    def test_an_unlinked_page_can_then_be_deleted(self):
        from cms_api.services.pages import campaign_dependencies
        from cms_api.tests import factories
        owner = factories.user('page-owner')
        page = factories.page(owner, slug='old-sale')
        campaign = make_campaign(
            name='Done', state=CampaignState.CANCELLED, cms_page=page)
        self.assertEqual(len(campaign_dependencies(page)), 1)
        self.patch(campaign, cms_page=None)
        self.assertEqual(campaign_dependencies(page), [])


class PublicTests(APITestCase):
    def test_live_list_and_landing_page(self):
        product = make_product()
        live = make_live([product], name='Flash')
        make_campaign(name='Hidden Draft')
        later = make_campaign(
            name='Soon', start=timezone.now() + HOUR,
            end=timezone.now() + 2 * HOUR, state=CampaignState.PUBLISHED)
        listing = self.client.get(f'{PUBLIC}live/')
        self.assertEqual(listing.status_code, 200)
        self.assertEqual([c['slug'] for c in listing.data], ['flash'])
        page = self.client.get(f'{PUBLIC}{live.slug}/')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.data['name'], 'Flash')
        self.assertIn('server_time', page.data)
        self.assertEqual(
            self.client.get(f'{PUBLIC}{later.slug}/').status_code, 404)

    def test_the_landing_page_is_gone_after_the_end(self):
        live = make_live([make_product()])
        Campaign.objects.filter(pk=live.pk).update(
            end_at=timezone.now() - datetime.timedelta(seconds=1),
            start_at=timezone.now() - HOUR)
        self.assertEqual(
            self.client.get(f'{PUBLIC}{live.slug}/').status_code, 404)
        self.assertEqual(self.client.get(f'{PUBLIC}live/').data, [])


class ProductApiTests(APITestCase):
    def test_product_carries_the_campaign_and_filter_finds_it(self):
        product = make_product('Deal')
        plain = make_product('Plain')
        live = make_live([product], name='Flash', value='20')
        data = self.client.get(f'/api/v1/products/{product.pk}/').data
        self.assertEqual(data['campaign']['slug'], 'flash')
        self.assertEqual(data['effective_price'], D('800.00'))
        self.assertTrue(data['is_on_sale'])
        self.assertEqual(data['discount_percent'], 20)
        self.assertEqual(data['discount_ends_at'][:16],
                         live.end_at.isoformat()[:16]
                         .replace('+00:00', ''))
        self.assertIsNone(
            self.client.get(f'/api/v1/products/{plain.pk}/')
            .data['campaign'])
        listing = self.client.get('/api/v1/products/', {'campaign': 'flash'})
        self.assertEqual([p['id'] for p in listing.data['results']],
                         [product.pk])

    def test_an_unknown_or_scheduled_campaign_filter_lists_nothing(self):
        make_product('Anything')
        now = timezone.now()
        later = make_campaign(
            name='Later', products=[make_product('In')],
            start=now + HOUR, end=now + 2 * HOUR,
            state=CampaignState.PUBLISHED)
        for slug in ('nope', later.slug):
            data = self.client.get('/api/v1/products/', {'campaign': slug})
            self.assertEqual(data.data['results'], [], slug)

    def test_price_sort_and_on_sale_filter_see_campaign_prices(self):
        cheap = make_product('Cheap', price='900.00')
        deal = make_product('Deal', price='1000.00')
        make_live([deal], value='50')
        asc = self.client.get('/api/v1/products/', {'ordering': 'price_low'})
        self.assertEqual([p['id'] for p in asc.data['results']],
                         [deal.pk, cheap.pk])
        sale = self.client.get('/api/v1/products/', {'on_sale': 'true'})
        self.assertEqual([p['id'] for p in sale.data['results']],
                         [deal.pk])

    def test_staff_see_a_scheduled_campaign_but_the_public_does_not(self):
        product = make_product('Soon')
        now = timezone.now()
        campaign = make_campaign(
            name='Soon Sale', products=[product], start=now + HOUR,
            end=now + 2 * HOUR, state=CampaignState.PUBLISHED)
        CampaignProduct.objects.create(campaign=campaign, product=product)
        url = f'/api/v1/products/{product.pk}/'
        self.assertIsNone(self.client.get(url).data['scheduled_campaign'])
        self.assertIsNone(self.client.get(url).data['campaign'])
        self.client.force_authenticate(make_user('viewer', 'view_campaign'))
        self.assertEqual(
            self.client.get(url).data['scheduled_campaign']['slug'],
            'soon-sale')

    def test_upcoming_products_hide_campaign_info_from_consumers(self):
        product = make_product('Up', is_upcoming=True)
        make_live([product])
        data = self.client.get(f'/api/v1/products/{product.pk}/').data
        self.assertIsNone(data['campaign'])
        self.assertIsNone(data['effective_price'])

    def test_listing_does_not_query_per_product(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for i in range(2):
            make_live([make_product(f'a{i}')], name=f'S{i}')
        with CaptureQueriesContext(connection) as small:
            self.client.get('/api/v1/products/')
        for i in range(2, 8):
            make_live([make_product(f'a{i}')], name=f'S{i}')
        with CaptureQueriesContext(connection) as large:
            self.client.get('/api/v1/products/')
        self.assertEqual(len(small), len(large))
        self.assertEqual(Product.objects.count(), 8)


class DiscountedCountTests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(make_user('viewer', 'view_campaign'))
        self.now = timezone.now()

    def test_the_list_and_detail_count_only_discounted_products(self):
        products = [
            make_product('Plain'),
            make_product('Cheap', price='5.00'),
            make_product('Upcoming', is_upcoming=True),
            make_product('Sold out', is_out_of_stock=True),
        ]
        campaign = make_live(products, rule='FLAT', value='10')
        row = self.client.get(URL).data['results'][0]
        self.assertEqual(row['product_count'], 4)
        self.assertEqual(row['discounted_count'], 1)
        detail = self.client.get(f'{URL}{campaign.pk}/').data
        self.assertEqual(detail['discounted_count'], 1)

    def test_an_override_is_judged_on_its_own(self):
        product = make_product('Mouse', price='100.00')
        campaign = make_live([product], rule='FLAT', value='500')
        self.assertEqual(
            self.client.get(URL).data['results'][0]['discounted_count'], 0)
        CampaignProduct.objects.filter(campaign=campaign).update(
            override_type='FLAT', override_value=D('10'))
        self.assertEqual(
            self.client.get(URL).data['results'][0]['discounted_count'], 1)

    def test_a_campaign_without_products_counts_zero(self):
        make_campaign()
        row = self.client.get(URL).data['results'][0]
        self.assertEqual(row['discounted_count'], 0)

    def test_the_count_matches_the_product_list(self):
        products = [make_product(f'P{i}', price=str(5 + i * 10))
                    for i in range(5)]
        campaign = make_live(products, rule='FLAT', value='30')
        counted = self.client.get(
            f'{URL}{campaign.pk}/').data['discounted_count']
        listed = self.client.get(
            f'/api/v1/products/?campaign={campaign.slug}').data['count']
        self.assertEqual(counted, listed)
