# cms_api/tests/test_api_cms_page_url_cascade.py
"""Regression tests for URL hierarchy upkeep.

Changing a page's slug must repath every descendant's ``url_path`` so
the tree stays consistent. This is delegated to Wagtail's ``Page.save``
(``_update_descendant_url_paths``); these tests pin that invariant so a
future ``save(update_fields=...)`` that drops ``slug`` cannot silently
break it.
"""
from rest_framework.test import APITestCase

from cms_api.models import CmsPage
from cms_api.tests import factories
from cms_api.services.pages import rollback_page, update_page


PAGES_URL = '/api/v1/cms/pages/'


class CmsPageUrlCascadeTestCase(APITestCase):
    def setUp(self):
        self.user = factories.grant(
            factories.user('cms-url-cascade'),
            CmsPage,
            'view_cmspage',
            'add_cmspage',
            'change_cmspage',
            'publish_cms_page',
        )

    def authenticate(self):
        self.client.force_authenticate(user=self.user)

    def test_slug_change_repaths_descendants(self):
        self.authenticate()
        parent = factories.page(self.user, slug='parent', title='Parent')
        child = factories.page(
            self.user, slug='child', title='Child', parent=parent,
        )
        grand = factories.page(
            self.user, slug='grand', title='Grand', parent=child,
        )

        response = self.client.patch(
            f'{PAGES_URL}{parent.id}/',
            {'slug': 'renamed'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        parent.refresh_from_db()
        child.refresh_from_db()
        grand.refresh_from_db()
        self.assertEqual(parent.url_path, '/renamed/')
        self.assertEqual(child.url_path, '/renamed/child/')
        self.assertEqual(grand.url_path, '/renamed/child/grand/')

    def test_slug_change_with_sections_still_repaths(self):
        parent = factories.page(self.user, slug='parent', title='Parent')
        child = factories.page(
            self.user, slug='child', title='Child', parent=parent,
        )
        row = factories.page_row('Row', content=factories.hero_content())

        update_page(
            page=parent,
            validated_data={'slug': 'renamed', 'sections': [row]},
            user=self.user,
        )

        child.refresh_from_db()
        self.assertEqual(child.url_path, '/renamed/child/')

    def test_rollback_after_rename_repaths_descendants(self):
        parent = factories.page(self.user, slug='parent', title='Parent')
        child = factories.page(
            self.user, slug='child', title='Child', parent=parent,
        )
        first = parent.revisions.order_by('id').first()

        update_page(
            page=parent,
            validated_data={'slug': 'zzz'},
            user=self.user,
        )
        rollback_page(
            page=parent, revision_id=first.id, user=self.user,
        )

        parent.refresh_from_db()
        child.refresh_from_db()
        self.assertEqual(parent.url_path, '/parent/')
        self.assertEqual(child.url_path, '/parent/child/')
