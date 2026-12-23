# cms_api/tests/test_api_cms_section_new_types.py
"""Tests for the announcement_marquee section type and the features
item block's new optional badge/url fields (issue #909)."""
from rest_framework.test import APITestCase

from cms_api.models import CmsSection
from cms_api.sections import SECTION_TYPES
from cms_api.tests import factories


SECTIONS_URL = '/api/v1/cms/sections/'
SECTION_TYPES_URL = '/api/v1/cms/section-types/'


def detail_url(section):
    return f'{SECTIONS_URL}{section.id}/'


class CmsSectionNewTypesTestCase(APITestCase):
    def setUp(self):
        self.editor = factories.grant(
            factories.user('cms-editor'),
            CmsSection,
            'view_cmssection',
            'add_cmssection',
            'change_cmssection',
        )

    def authenticate(self):
        self.client.force_authenticate(user=self.editor)


class AnnouncementMarqueeTests(CmsSectionNewTypesTestCase):
    def test_create_with_messages_succeeds(self):
        self.authenticate()

        response = self.client.post(
            SECTIONS_URL,
            {
                'name': 'Announcement bar',
                'section_type': 'announcement_marquee',
                'content': factories.marquee_content(['Free shipping']),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data['content'][0]['value']['messages'],
            ['Free shipping'],
        )

    def test_create_with_no_messages_is_rejected(self):
        self.authenticate()

        response = self.client.post(
            SECTIONS_URL,
            {
                'name': 'Announcement bar',
                'section_type': 'announcement_marquee',
                'content': factories.marquee_content([]),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('content', response.data['errors'])

    def test_schema_describes_messages_as_a_char_list(self):
        self.authenticate()

        response = self.client.get(SECTION_TYPES_URL)

        row = next(
            row for row in response.data
            if row['type'] == 'announcement_marquee'
        )
        messages = row['content']['fields'][0]
        self.assertEqual(messages['name'], 'messages')
        self.assertEqual(messages['type'], 'list')


class FeaturesBadgeAndUrlTests(CmsSectionNewTypesTestCase):
    def test_create_with_badge_and_url_round_trips(self):
        self.authenticate()
        items = [{
            'icon': 'sparkles',
            'title': 'AI Mode',
            'description': 'Intelligent hardware recommendations',
            'badge': 'New',
            'url': '/ai-mode/',
        }]

        response = self.client.post(
            SECTIONS_URL,
            {
                'name': 'Quick links',
                'section_type': 'features',
                'content': factories.features_content(items),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        saved_item = response.data['content'][0]['value']['items'][0]
        self.assertEqual(saved_item['badge'], 'New')
        self.assertEqual(saved_item['url'], '/ai-mode/')

    def test_create_without_badge_or_url_still_succeeds(self):
        """Pre-existing `features` content saved before this change never
        set badge/url; both must stay optional."""
        self.authenticate()
        items = [{
            'icon': 'wrench',
            'title': 'Repair Hub',
            'description': 'Hardware repair & diagnostics',
        }]

        response = self.client.post(
            SECTIONS_URL,
            {
                'name': 'Quick links',
                'section_type': 'features',
                'content': factories.features_content(items),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        saved_item = response.data['content'][0]['value']['items'][0]
        self.assertEqual(saved_item['badge'], '')
        self.assertEqual(saved_item['url'], '')

    def test_schema_describes_badge_and_url_fields(self):
        self.authenticate()

        response = self.client.get(SECTION_TYPES_URL)

        row = next(
            row for row in response.data
            if row['type'] == 'features'
        )
        item_fields = {
            field['name']: field
            for field in row['content']['fields'][1]['item']['fields']
        }
        self.assertIn('badge', item_fields)
        self.assertIn('url', item_fields)
        self.assertFalse(item_fields['badge']['required'])
        self.assertFalse(item_fields['url']['required'])


class SectionTypeRegistryTests(APITestCase):
    def test_announcement_marquee_is_registered(self):
        self.assertIn('announcement_marquee', SECTION_TYPES)
