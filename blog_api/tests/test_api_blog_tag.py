# blog_api/tests/test_api_blog_tag.py
from django.db import connection
from django.test.utils import CaptureQueriesContext

from rest_framework.test import APITestCase

from blog_api.models import BlogPost, BlogTag
from blog_api.tests import factories


TAGS_URL = '/api/v1/blog/tags/'


def detail_url(tag):
    return f'{TAGS_URL}{tag.id}/'


class BlogTagApiTestCase(APITestCase):
    def setUp(self):
        self.manager = factories.grant(
            factories.user('tag-manager'),
            BlogTag,
            'view_blogtag',
            'add_blogtag',
            'change_blogtag',
            'delete_blogtag',
        )
        self.outsider = factories.user('tag-outsider')

    def authenticate(self, user=None):
        self.client.force_authenticate(user=user or self.manager)


class BlogTagCrudTests(BlogTagApiTestCase):
    def test_list_is_public_and_paginated(self):
        factories.tag('Routine')

        response = self.client.get(TAGS_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
        for key in ['count', 'total_pages', 'current_page', 'results']:
            self.assertIn(key, response.data)

    def test_detail_is_public(self):
        tag = factories.tag('Routine')

        response = self.client.get(detail_url(tag))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['name'], 'Routine')

    def test_create_generates_the_slug(self):
        self.authenticate()

        response = self.client.post(
            TAGS_URL,
            {'name': 'Skin Care Routine'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['slug'], 'skin-care-routine')

    def test_create_ignores_a_client_supplied_slug(self):
        self.authenticate()

        response = self.client.post(
            TAGS_URL,
            {'name': 'Routine', 'slug': 'chosen-by-the-client'},
            format='json',
        )

        self.assertEqual(response.data['slug'], 'routine')

    def test_create_records_the_actor(self):
        self.authenticate()

        response = self.client.post(
            TAGS_URL,
            {'name': 'Routine'},
            format='json',
        )
        tag = BlogTag.objects.get(pk=response.data['id'])

        self.assertEqual(tag.created_by, self.manager)
        self.assertEqual(tag.updated_by, self.manager)

    def test_create_does_not_accept_a_legacy_id(self):
        self.authenticate()

        response = self.client.post(
            TAGS_URL,
            {'name': 'Routine', 'legacy_id': 99},
            format='json',
        )
        tag = BlogTag.objects.get(pk=response.data['id'])

        self.assertIsNone(tag.legacy_id)

    def test_create_rejects_a_duplicate_name_case_insensitively(self):
        self.authenticate()
        factories.tag('Routine')

        response = self.client.post(
            TAGS_URL,
            {'name': 'routine'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(BlogTag.objects.count(), 1)

    def test_update_renames_without_changing_the_slug(self):
        self.authenticate()
        tag = factories.tag('Routine')

        response = self.client.put(
            detail_url(tag),
            {'name': 'Routines', 'slug': 'client-slug'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['name'], 'Routines')
        self.assertEqual(response.data['slug'], 'routine')

    def test_update_rejects_a_name_another_tag_already_uses(self):
        self.authenticate()
        factories.tag('Routine')
        other = factories.tag('Tips')

        response = self.client.patch(
            detail_url(other),
            {'name': 'Routine'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_update_accepts_the_tags_own_name_unchanged(self):
        self.authenticate()
        tag = factories.tag('Routine')

        response = self.client.patch(
            detail_url(tag),
            {'name': 'Routine'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)

    def test_delete_soft_deletes_the_tag(self):
        self.authenticate()
        tag = factories.tag('Routine')

        response = self.client.delete(detail_url(tag))
        tag.refresh_from_db()

        self.assertEqual(response.status_code, 204)
        self.assertFalse(tag.is_active)
        self.assertIsNotNone(tag.deleted_at)
        self.assertEqual(tag.updated_by, self.manager)

    def test_delete_is_blocked_while_a_post_uses_the_tag(self):
        self.authenticate()
        tag = factories.tag('Routine')
        factories.post(tags=[tag])

        response = self.client.delete(detail_url(tag))
        tag.refresh_from_db()

        self.assertEqual(response.status_code, 400)
        self.assertTrue(tag.is_active)

    def test_delete_succeeds_once_the_last_post_detaches(self):
        self.authenticate()
        tag = factories.tag('Routine')
        post = factories.post(tags=[tag])
        post.tags.remove(tag)

        response = self.client.delete(detail_url(tag))
        tag.refresh_from_db()

        self.assertEqual(response.status_code, 204)
        self.assertFalse(tag.is_active)

    def test_a_soft_deleted_tag_disappears_from_the_public_list(self):
        tag = factories.tag('Routine')
        tag.soft_delete()

        listed = self.client.get(TAGS_URL)
        retrieved = self.client.get(detail_url(tag))

        self.assertEqual(listed.data['count'], 0)
        self.assertEqual(retrieved.status_code, 404)

    def test_search_matches_the_name(self):
        factories.tag('Routine')
        factories.tag('Tips')

        response = self.client.get(f'{TAGS_URL}?search=Rout')

        self.assertEqual(response.data['count'], 1)


class BlogTagPermissionTests(BlogTagApiTestCase):
    def test_writes_require_authentication(self):
        tag = factories.tag('Routine')

        self.assertEqual(
            self.client.post(TAGS_URL, {'name': 'New'}).status_code,
            401,
        )
        self.assertEqual(
            self.client.delete(detail_url(tag)).status_code,
            401,
        )

    def test_create_requires_the_add_permission(self):
        self.authenticate(self.outsider)

        response = self.client.post(
            TAGS_URL,
            {'name': 'Routine'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_update_requires_the_change_permission(self):
        self.authenticate(self.outsider)
        tag = factories.tag('Routine')

        response = self.client.patch(
            detail_url(tag),
            {'name': 'Renamed'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_delete_requires_the_delete_permission(self):
        self.authenticate(self.outsider)
        tag = factories.tag('Routine')

        response = self.client.delete(detail_url(tag))

        self.assertEqual(response.status_code, 403)

    def test_a_holder_of_add_alone_cannot_delete(self):
        user = factories.grant(
            factories.user('tag-adder'),
            BlogTag,
            'add_blogtag',
        )
        self.authenticate(user)
        tag = factories.tag('Routine')

        self.assertEqual(
            self.client.post(
                TAGS_URL,
                {'name': 'Fresh'},
                format='json',
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.delete(detail_url(tag)).status_code,
            403,
        )


class BlogTagFilterTests(BlogTagApiTestCase):
    def test_no_blog_post_true_returns_only_unused_tags(self):
        factories.tag('Unused')
        used = factories.tag('Used')
        factories.post(tags=[used], published=True)

        response = self.client.get(
            TAGS_URL,
            {'no_blog_post': 'true'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['name'] for item in response.data['results']],
            ['Unused'],
        )

    def test_no_blog_post_false_returns_only_used_tags(self):
        factories.tag('Unused')
        used = factories.tag('Used')
        factories.post(tags=[used], published=True)

        response = self.client.get(
            TAGS_URL,
            {'no_blog_post': 'false'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['name'] for item in response.data['results']],
            ['Used'],
        )

    def test_a_draft_post_does_not_count_for_the_public(self):
        tag = factories.tag('Routine')
        factories.post(tags=[tag])

        unused = self.client.get(TAGS_URL, {'no_blog_post': 'true'})
        used = self.client.get(TAGS_URL, {'no_blog_post': 'false'})

        self.assertEqual(
            [item['name'] for item in unused.data['results']],
            ['Routine'],
        )
        self.assertEqual(used.data['count'], 0)

    def test_a_draft_post_does_not_count_for_a_caller_without_view(self):
        tag = factories.tag('Routine')
        factories.post(tags=[tag])
        self.authenticate(self.outsider)

        response = self.client.get(TAGS_URL, {'no_blog_post': 'false'})

        self.assertEqual(response.data['count'], 0)

    def test_a_draft_post_counts_for_a_caller_who_can_view_posts(self):
        tag = factories.tag('Routine')
        factories.post(tags=[tag])
        editor = factories.grant(
            factories.user('tag-editor'),
            BlogPost,
            'view_blogpost',
        )
        self.authenticate(editor)

        unused = self.client.get(TAGS_URL, {'no_blog_post': 'true'})
        used = self.client.get(TAGS_URL, {'no_blog_post': 'false'})

        self.assertEqual(unused.data['count'], 0)
        self.assertEqual(
            [item['name'] for item in used.data['results']],
            ['Routine'],
        )

    def test_an_inactive_post_does_not_count(self):
        tag = factories.tag('Routine')
        post = factories.post(tags=[tag], published=True)
        post.is_active = False
        post.save()

        response = self.client.get(
            TAGS_URL,
            {'no_blog_post': 'true'},
        )

        self.assertEqual(
            [item['name'] for item in response.data['results']],
            ['Routine'],
        )

    def test_a_soft_deleted_post_does_not_count(self):
        tag = factories.tag('Routine')
        post = factories.post(tags=[tag], published=True)
        post.soft_delete()

        response = self.client.get(
            TAGS_URL,
            {'no_blog_post': 'true'},
        )

        self.assertEqual(
            [item['name'] for item in response.data['results']],
            ['Routine'],
        )

    def test_is_active_filter_still_works(self):
        factories.tag('Live')
        inactive = factories.tag('Hidden')
        inactive.is_active = False
        inactive.save()

        response = self.client.get(
            TAGS_URL,
            {'is_active': 'true'},
        )

        self.assertEqual(
            [item['name'] for item in response.data['results']],
            ['Live'],
        )

    def test_the_filter_does_not_add_queries_per_tag(self):
        used = factories.tag('Used')
        factories.post(tags=[used])
        factories.tag('Unused')

        with CaptureQueriesContext(connection) as small:
            self.client.get(
                TAGS_URL,
                {'no_blog_post': 'true'},
            )

        for index in range(4):
            extra_used = factories.tag(f'Used {index}')
            factories.post(title=f'Extra {index}', tags=[extra_used])
            factories.tag(f'Unused {index}')

        with CaptureQueriesContext(connection) as large:
            self.client.get(
                TAGS_URL,
                {'no_blog_post': 'true'},
            )

        self.assertEqual(len(small), len(large))

    def test_inappropriate_true_returns_only_tags_failing_the_rule(self):
        factories.tag('Routine')
        factories.tag('Sale #1')

        response = self.client.get(
            TAGS_URL,
            {'inappropriate': 'true'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['name'] for item in response.data['results']],
            ['Sale #1'],
        )

    def test_inappropriate_false_returns_only_tags_passing_the_rule(self):
        factories.tag('Routine')
        factories.tag('Sale #1')

        response = self.client.get(
            TAGS_URL,
            {'inappropriate': 'false'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['name'] for item in response.data['results']],
            ['Routine'],
        )

    def test_inappropriate_catches_a_name_with_no_letters_or_digits(self):
        # A custom slug is supplied because the name alone cannot
        # produce one; see `generate_blog_tag_slug`.
        factories.tag('...', slug='ellipsis')

        response = self.client.get(
            TAGS_URL,
            {'inappropriate': 'true'},
        )

        self.assertEqual(response.data['count'], 1)

    def test_inappropriate_filter_does_not_add_queries_per_tag(self):
        factories.tag('Routine')
        factories.tag('Sale #1')

        with CaptureQueriesContext(connection) as small:
            self.client.get(
                TAGS_URL,
                {'inappropriate': 'true'},
            )

        for index in range(4):
            factories.tag(f'Routine {index}')
            factories.tag(f'Bad #{index}')

        with CaptureQueriesContext(connection) as large:
            self.client.get(
                TAGS_URL,
                {'inappropriate': 'true'},
            )

        self.assertEqual(len(small), len(large))


class BlogTagCountTests(BlogTagApiTestCase):
    url = f'{TAGS_URL}counts/'

    def test_the_endpoint_is_public(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

    def test_it_lists_tags_with_their_published_post_counts(self):
        tag = factories.tag('Skincare')
        factories.post(title='One', published=True, tags=[tag])
        factories.post(title='Two', published=True, tags=[tag])

        response = self.client.get(self.url)

        self.assertEqual(response.data['results'], [
            {
                'id': tag.id,
                'name': 'Skincare',
                'blog_post_count': 2,
            },
        ])

    def test_it_counts_only_published_active_undeleted_posts(self):
        tag = factories.tag('Skincare')
        factories.post(title='Live', published=True, tags=[tag])
        factories.post(title='Draft', tags=[tag])
        inactive = factories.post(
            title='Inactive', published=True, tags=[tag],
        )
        inactive.is_active = False
        inactive.save()
        deleted = factories.post(
            title='Deleted', published=True, tags=[tag],
        )
        deleted.soft_delete()

        response = self.client.get(self.url)

        self.assertEqual(
            response.data['results'][0]['blog_post_count'], 1,
        )

    def test_it_omits_tags_without_published_posts(self):
        tag = factories.tag('Skincare')
        factories.post(title='Draft', tags=[tag])

        response = self.client.get(self.url)

        self.assertEqual(response.data['count'], 0)

    def test_it_omits_inactive_or_deleted_tags(self):
        active = factories.tag('Active')
        factories.post(title='One', published=True, tags=[active])
        inactive = factories.tag('Inactive')
        factories.post(title='One', published=True, tags=[inactive])
        inactive.is_active = False
        inactive.save()
        deleted = factories.tag('Deleted')
        factories.post(title='One', published=True, tags=[deleted])
        deleted.soft_delete()

        response = self.client.get(self.url)

        self.assertEqual(
            [row['id'] for row in response.data['results']],
            [active.id],
        )

    def test_a_post_counts_on_each_of_its_tags(self):
        first = factories.tag('First')
        second = factories.tag('Second')
        factories.post(title='One', published=True, tags=[first, second])

        response = self.client.get(self.url)

        self.assertEqual(
            {row['name']: row['blog_post_count']
             for row in response.data['results']},
            {'First': 1, 'Second': 1},
        )

    def test_it_sorts_by_post_count_then_name(self):
        busy = factories.tag('Busy')
        factories.post(title='One', published=True, tags=[busy])
        factories.post(title='Two', published=True, tags=[busy])
        alpha = factories.tag('Alpha')
        factories.post(title='Three', published=True, tags=[alpha])
        zulu = factories.tag('Zulu')
        factories.post(title='Four', published=True, tags=[zulu])

        response = self.client.get(self.url)

        self.assertEqual(
            [row['name'] for row in response.data['results']],
            ['Busy', 'Alpha', 'Zulu'],
        )

    def test_the_response_carries_only_id_name_and_count(self):
        tag = factories.tag('Skincare')
        factories.post(title='One', published=True, tags=[tag])

        response = self.client.get(self.url)

        self.assertEqual(
            sorted(response.data['results'][0].keys()),
            ['blog_post_count', 'id', 'name'],
        )


class BlogTagNameRuleTests(BlogTagApiTestCase):
    def test_create_normalizes_the_name(self):
        self.authenticate()

        response = self.client.post(
            TAGS_URL,
            {'name': '  seo   tips '},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['name'], 'Seo Tips')
        self.assertEqual(response.data['slug'], 'seo-tips')

    def test_create_rejects_an_empty_name(self):
        self.authenticate()

        response = self.client.post(
            TAGS_URL,
            {'name': '   '},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_create_rejects_decorative_characters(self):
        self.authenticate()

        response = self.client.post(
            TAGS_URL,
            {'name': 'sale #1'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_create_rejects_a_duplicate_after_normalization(self):
        self.authenticate()
        factories.tag('Seo Tips')

        response = self.client.post(
            TAGS_URL,
            {'name': 'seo tips'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(BlogTag.objects.count(), 1)

    def test_update_normalizes_the_name_and_keeps_the_slug(self):
        self.authenticate()
        tag = factories.tag('Routine')

        response = self.client.patch(
            detail_url(tag),
            {'name': '  advanced   skin care '},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['name'], 'Advanced Skin Care')
        self.assertEqual(response.data['slug'], 'routine')


def fix_name_url(tag):
    return f'{TAGS_URL}{tag.id}/fix-name/'


FIX_NAMES_URL = f'{TAGS_URL}fix-names/'


class BlogTagFixNameApiTests(BlogTagApiTestCase):
    def test_fix_name_rewrites_an_inappropriate_tag(self):
        self.authenticate()
        tag = factories.tag('Sale #1', slug='sale')

        response = self.client.post(fix_name_url(tag))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['name'], 'Sale 1')
        self.assertEqual(response.data['slug'], 'sale')

    def test_fix_name_is_a_no_op_on_an_appropriate_tag(self):
        self.authenticate()
        tag = factories.tag('Routine')

        response = self.client.post(fix_name_url(tag))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['name'], 'Routine')

    def test_fix_name_rejects_an_unfixable_tag(self):
        self.authenticate()
        tag = factories.tag('...', slug='ellipsis')

        response = self.client.post(fix_name_url(tag))

        self.assertEqual(response.status_code, 400)
        tag.refresh_from_db()
        self.assertEqual(tag.name, '...')

    def test_fix_name_rejects_a_colliding_tag(self):
        self.authenticate()
        factories.tag('Sale 1')
        tag = factories.tag('Sale #1', slug='sale-other')

        response = self.client.post(fix_name_url(tag))

        self.assertEqual(response.status_code, 400)
        tag.refresh_from_db()
        self.assertEqual(tag.name, 'Sale #1')

    def test_fix_name_requires_the_change_permission(self):
        self.authenticate(self.outsider)
        tag = factories.tag('Sale #1', slug='sale')

        response = self.client.post(fix_name_url(tag))

        self.assertEqual(response.status_code, 403)

    def test_fix_name_requires_authentication(self):
        tag = factories.tag('Sale #1', slug='sale')

        response = self.client.post(fix_name_url(tag))

        self.assertEqual(response.status_code, 401)

    def test_fix_names_fixes_every_inappropriate_tag(self):
        self.authenticate()
        factories.tag('Routine')
        factories.tag('Sale #1', slug='sale')
        factories.tag('wow!', slug='wow')

        response = self.client.post(FIX_NAMES_URL)

        self.assertEqual(response.status_code, 200)
        fixed_names = {item['new_name'] for item in response.data['fixed']}
        self.assertEqual(fixed_names, {'Sale 1', 'Wow'})
        self.assertEqual(response.data['skipped'], [])

    def test_fix_names_reports_unfixable_tags_as_skipped(self):
        self.authenticate()
        factories.tag('...', slug='ellipsis')

        response = self.client.post(FIX_NAMES_URL)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['fixed'], [])
        self.assertEqual(len(response.data['skipped']), 1)
        self.assertEqual(response.data['skipped'][0]['name'], '...')

    def test_fix_names_requires_the_change_permission(self):
        self.authenticate(self.outsider)

        response = self.client.post(FIX_NAMES_URL)

        self.assertEqual(response.status_code, 403)

    def test_fix_names_requires_authentication(self):
        response = self.client.post(FIX_NAMES_URL)

        self.assertEqual(response.status_code, 401)

    def test_fix_names_scoped_by_ids_touches_only_those_tags(self):
        self.authenticate()
        bad = factories.tag('Sale #1', slug='sale')
        other_bad = factories.tag('wow!', slug='wow')

        response = self.client.post(f'{FIX_NAMES_URL}?ids={bad.id}')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['id'] for item in response.data['fixed']], [bad.id],
        )
        other_bad.refresh_from_db()
        self.assertEqual(other_bad.name, 'wow!')

    def test_fix_names_scoped_by_comma_separated_ids(self):
        self.authenticate()
        first = factories.tag('Sale #1', slug='sale')
        second = factories.tag('wow!', slug='wow')

        response = self.client.post(
            f'{FIX_NAMES_URL}?ids={first.id},{second.id}',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {item['id'] for item in response.data['fixed']},
            {first.id, second.id},
        )

    def test_fix_names_scoped_by_slugs(self):
        self.authenticate()
        bad = factories.tag('Sale #1', slug='sale')
        other_bad = factories.tag('wow!', slug='wow')

        response = self.client.post(f'{FIX_NAMES_URL}?slugs=sale')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [item['id'] for item in response.data['fixed']], [bad.id],
        )
        other_bad.refresh_from_db()
        self.assertEqual(other_bad.name, 'wow!')

    def test_fix_names_reports_unmatched_ids_and_slugs(self):
        self.authenticate()
        tag = factories.tag('Sale #1', slug='sale')

        response = self.client.post(
            f'{FIX_NAMES_URL}?ids={tag.id},999&slugs=ghost-slug',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['not_found'],
            [
                {'identifier': '999', 'type': 'id'},
                {'identifier': 'ghost-slug', 'type': 'slug'},
            ],
        )

    def test_fix_names_rejects_an_invalid_id(self):
        self.authenticate()

        response = self.client.post(f'{FIX_NAMES_URL}?ids=not-a-number')

        self.assertEqual(response.status_code, 400)
