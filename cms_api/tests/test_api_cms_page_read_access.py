# cms_api/tests/test_api_cms_page_read_access.py
"""Management reads of CMS pages (draft content) need ``view_cmspage``;
the anonymous read path is ``/cms/public/pages/`` only."""
from rest_framework.test import APITestCase

from cms_api.models import CmsPage
from cms_api.tests import factories


PAGES_URL = '/api/v1/cms/pages/'
PUBLIC_URL = '/api/v1/cms/public/pages/'


class CmsPageReadAccessTests(APITestCase):
    def setUp(self):
        self.author = factories.user('cms-read-author')
        self.draft = factories.page(
            self.author, slug='secret-draft', title='Secret draft',
        )
        self.urls = [
            PAGES_URL,
            f'{PAGES_URL}{self.draft.id}/',
            f'{PAGES_URL}{self.draft.slug}/',
            f'{PAGES_URL}{self.draft.id}/revisions/',
        ]

    def assert_refused(self, expected):
        for url in self.urls:
            response = self.client.get(url)
            self.assertEqual(
                response.status_code, expected, url,
            )
            self.assertNotIn(b'Secret draft', response.content, url)

    def test_anonymous_is_refused(self):
        self.assert_refused(401)

    def test_customer_without_permission_is_refused(self):
        customer = factories.user('cms-read-customer', role='CUSTOMER')
        self.client.force_authenticate(user=customer)
        self.assert_refused(403)

    def test_staff_without_view_permission_is_refused(self):
        staff = factories.user('cms-read-noperm', role='STAFF')
        self.client.force_authenticate(user=staff)
        self.assert_refused(403)

    def test_staff_with_view_permission_reads_drafts(self):
        staff = factories.grant(
            factories.user('cms-read-staff', role='STAFF'),
            CmsPage,
            'view_cmspage',
        )
        self.client.force_authenticate(user=staff)

        listing = self.client.get(PAGES_URL)
        self.assertEqual(listing.status_code, 200)
        self.assertIn(
            self.draft.id,
            [row['id'] for row in listing.data['results']],
        )
        for url in self.urls[1:]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_public_endpoint_stays_anonymous_and_hides_drafts(self):
        response = self.client.get(PUBLIC_URL)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'Secret draft', response.content)
