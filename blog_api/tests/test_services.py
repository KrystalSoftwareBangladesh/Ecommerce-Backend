# blog_api/tests/test_services.py
from django.test import TestCase

from rest_framework.exceptions import ValidationError

from blog_api.models import BlogPostStatus, BlogTag
from blog_api.services import (
    add_blog_post_tags,
    create_blog_post,
    create_blog_tag,
    delete_blog_post,
    fix_all_blog_tag_names,
    fix_blog_tag_name,
    generate_blog_tag_slug,
    is_blog_tag_name_appropriate,
    normalize_blog_tag_name,
    publish_blog_post,
    remove_blog_post_tag,
    sanitize_blog_tag_name,
    unpublish_blog_post,
    update_blog_post,
    update_blog_tag,
    validate_blog_tag_slug,
)
from blog_api.tests import factories


class BlogPostServiceTests(TestCase):
    def setUp(self):
        self.user = factories.user('editor')

    def test_create_always_produces_a_draft(self):
        post = create_blog_post(
            validated_data={
                'title': 'Winter routine',
                'content': '<p>Body</p>',
                'status': BlogPostStatus.PUBLISHED,
            },
            user=self.user,
        )

        self.assertEqual(post.status, BlogPostStatus.DRAFT)
        self.assertIsNone(post.published_at)

    def test_create_defaults_the_author_to_the_acting_user(self):
        post = create_blog_post(
            validated_data={'title': 'Mine'},
            user=self.user,
        )

        self.assertEqual(post.author, self.user)
        self.assertEqual(post.created_by, self.user)

    def test_create_keeps_an_explicit_author(self):
        author = factories.user('guest-writer')

        post = create_blog_post(
            validated_data={'title': 'Guest post', 'author': author},
            user=self.user,
        )

        self.assertEqual(post.author, author)
        self.assertEqual(post.created_by, self.user)

    def test_create_attaches_categories_and_tags(self):
        categories = [factories.category('Skincare')]
        tags = [factories.tag('Routine')]

        post = create_blog_post(
            validated_data={
                'title': 'Tagged',
                'categories': categories,
                'tags': tags,
            },
            user=self.user,
        )

        self.assertEqual(list(post.categories.all()), categories)
        self.assertEqual(list(post.tags.all()), tags)

    def test_update_leaves_a_published_post_published(self):
        post = factories.post(published=True)
        published_at = post.published_at

        updated = update_blog_post(
            post=post,
            validated_data={'title': 'Edited title'},
            user=self.user,
        )

        self.assertEqual(updated.status, BlogPostStatus.PUBLISHED)
        self.assertEqual(updated.published_at, published_at)
        self.assertEqual(updated.updated_by, self.user)

    def test_update_only_touches_relations_that_were_supplied(self):
        tags = [factories.tag('Routine')]
        post = factories.post(tags=tags)

        update_blog_post(
            post=post,
            validated_data={'title': 'Edited'},
            user=self.user,
        )

        self.assertEqual(list(post.tags.all()), tags)

    def test_update_can_clear_relations_explicitly(self):
        post = factories.post(tags=[factories.tag('Routine')])

        update_blog_post(
            post=post,
            validated_data={'tags': []},
            user=self.user,
        )

        self.assertEqual(post.tags.count(), 0)

    def test_delete_soft_deletes_and_records_the_actor(self):
        post = factories.post()

        delete_blog_post(post=post, user=self.user)
        post.refresh_from_db()

        self.assertFalse(post.is_active)
        self.assertIsNotNone(post.deleted_at)
        self.assertEqual(post.updated_by, self.user)

    def test_publish_sets_the_status_and_the_publication_date(self):
        post = factories.post()

        published = publish_blog_post(post=post, user=self.user)

        self.assertEqual(published.status, BlogPostStatus.PUBLISHED)
        self.assertIsNotNone(published.published_at)

    def test_publishing_an_already_published_post_is_rejected(self):
        post = factories.post(published=True)

        with self.assertRaises(ValidationError):
            publish_blog_post(post=post, user=self.user)

    def test_unpublish_returns_to_draft_and_clears_the_date(self):
        post = factories.post(published=True)

        drafted = unpublish_blog_post(post=post, user=self.user)

        self.assertEqual(drafted.status, BlogPostStatus.DRAFT)
        self.assertIsNone(drafted.published_at)

    def test_unpublishing_a_draft_is_rejected(self):
        post = factories.post()

        with self.assertRaises(ValidationError):
            unpublish_blog_post(post=post, user=self.user)

    def test_republishing_stamps_a_new_publication_date(self):
        post = factories.post(published=True)
        first_published_at = post.published_at

        unpublish_blog_post(post=post, user=self.user)
        publish_blog_post(post=post, user=self.user)

        self.assertNotEqual(post.published_at, first_published_at)

    def test_add_tags_attaches_the_given_tags(self):
        post = factories.post()
        routine = factories.tag('Routine')
        tips = factories.tag('Tips')

        updated = add_blog_post_tags(
            post=post,
            tag_ids=[routine.id, tips.id],
            user=self.user,
        )

        self.assertEqual(
            set(updated.tags.values_list('name', flat=True)),
            {'Routine', 'Tips'},
        )
        self.assertEqual(updated.updated_by, self.user)

    def test_add_tags_skips_an_already_mapped_tag(self):
        tag = factories.tag('Routine')
        post = factories.post(tags=[tag])
        other = factories.tag('Tips')

        add_blog_post_tags(
            post=post,
            tag_ids=[tag.id, other.id],
            user=self.user,
        )

        self.assertEqual(post.tags.count(), 2)

    def test_add_tags_rejects_an_unknown_or_inactive_id(self):
        post = factories.post()
        inactive = factories.tag('Hidden', is_active=False)

        for bad_id in [999, inactive.id]:
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ValidationError):
                    add_blog_post_tags(
                        post=post,
                        tag_ids=[bad_id],
                        user=self.user,
                    )

        self.assertEqual(post.tags.count(), 0)

    def test_remove_tag_detaches_the_tag(self):
        tag = factories.tag('Routine')
        post = factories.post(tags=[tag])

        updated = remove_blog_post_tag(
            post=post,
            tag_id=tag.id,
            user=self.user,
        )

        self.assertEqual(updated.tags.count(), 0)
        self.assertEqual(updated.updated_by, self.user)

    def test_remove_tag_leaves_other_tags_untouched(self):
        routine = factories.tag('Routine')
        tips = factories.tag('Tips')
        post = factories.post(tags=[routine, tips])

        remove_blog_post_tag(post=post, tag_id=routine.id, user=self.user)

        self.assertEqual(
            list(post.tags.values_list('name', flat=True)), ['Tips'],
        )

    def test_remove_tag_rejects_an_unmapped_tag(self):
        post = factories.post()
        tag = factories.tag('Routine')

        with self.assertRaises(ValidationError):
            remove_blog_post_tag(post=post, tag_id=tag.id, user=self.user)


class BlogTagRuleTests(TestCase):
    def setUp(self):
        self.user = factories.user('tag-editor')

    def test_normalize_trims_collapses_and_title_cases(self):
        self.assertEqual(
            normalize_blog_tag_name(raw_name='  seo   tips '),
            'Seo Tips',
        )

    def test_normalize_keeps_meaningful_punctuation(self):
        self.assertEqual(
            normalize_blog_tag_name(
                raw_name='r&d (labs) 2.0 +extra',
            ),
            'R&D (Labs) 2.0 +Extra',
        )

    def test_normalize_rejects_an_empty_name(self):
        for raw_name in ['', '   ', None]:
            with self.subTest(raw_name=raw_name):
                with self.assertRaises(ValidationError):
                    normalize_blog_tag_name(raw_name=raw_name)

    def test_normalize_rejects_decorative_characters(self):
        bad_names = ['sale #1', '@mention', 'wow!', 'a_b', 'café']

        for raw_name in bad_names:
            with self.subTest(raw_name=raw_name):
                with self.assertRaises(ValidationError):
                    normalize_blog_tag_name(raw_name=raw_name)

    def test_normalize_rejects_a_name_with_no_letters_or_digits(self):
        with self.assertRaises(ValidationError):
            normalize_blog_tag_name(raw_name='...')

    def test_is_appropriate_accepts_a_name_that_passes_the_rule(self):
        self.assertTrue(
            is_blog_tag_name_appropriate(name='R&D (Labs) 2.0 +Extra'),
        )

    def test_is_appropriate_rejects_decorative_characters(self):
        bad_names = ['sale #1', '@mention', 'wow!', 'a_b', 'café']

        for name in bad_names:
            with self.subTest(name=name):
                self.assertFalse(is_blog_tag_name_appropriate(name=name))

    def test_is_appropriate_rejects_a_name_with_no_letters_or_digits(self):
        self.assertFalse(is_blog_tag_name_appropriate(name='...'))

    def test_is_appropriate_rejects_an_empty_name(self):
        for name in ['', None]:
            with self.subTest(name=name):
                self.assertFalse(is_blog_tag_name_appropriate(name=name))

    def test_is_appropriate_does_not_re_trim_or_collapse_whitespace(self):
        # Legacy-migrated names are judged as stored, not as they
        # would be rewritten by `normalize_blog_tag_name`.
        self.assertTrue(
            is_blog_tag_name_appropriate(name='  seo   tips  '),
        )

    def test_generate_slug_lowercases_and_hyphenates(self):
        self.assertEqual(
            generate_blog_tag_slug(name='Skin Care Routine'),
            'skin-care-routine',
        )

    def test_generate_slug_removes_special_characters(self):
        self.assertEqual(
            generate_blog_tag_slug(name='R&D (Labs) - 2.0'),
            'rd-labs-20',
        )

    def test_generate_slug_turns_underscores_into_hyphens(self):
        self.assertEqual(
            generate_blog_tag_slug(name='snake_case'),
            'snake-case',
        )

    def test_generate_slug_rejects_a_name_with_nothing_left(self):
        with self.assertRaises(ValidationError):
            generate_blog_tag_slug(name='???')

    def test_validate_slug_accepts_a_simple_slug(self):
        self.assertEqual(
            validate_blog_tag_slug(slug='skin-care-2'),
            'skin-care-2',
        )

    def test_validate_slug_rejects_malformed_slugs(self):
        bad_slugs = ['', 'My-Slug', 'a--b', '-a', 'a-', 'a_b', 'a b', 'tag!']

        for slug in bad_slugs:
            with self.subTest(slug=slug):
                with self.assertRaises(ValidationError):
                    validate_blog_tag_slug(slug=slug)

    def test_create_normalizes_the_name_and_generates_the_slug(self):
        tag = create_blog_tag(
            validated_data={'name': '  seo   tips '},
            user=self.user,
        )

        self.assertEqual(tag.name, 'Seo Tips')
        self.assertEqual(tag.slug, 'seo-tips')

    def test_update_rename_keeps_the_existing_slug(self):
        tag = factories.tag('Routine')

        updated = update_blog_tag(
            tag=tag,
            validated_data={'name': '  advanced   skin care '},
            user=self.user,
        )

        self.assertEqual(updated.name, 'Advanced Skin Care')
        self.assertEqual(updated.slug, 'routine')

    def test_update_accepts_a_manual_slug(self):
        tag = factories.tag('Routine')

        updated = update_blog_tag(
            tag=tag,
            validated_data={'slug': 'new-slug'},
            user=self.user,
        )

        self.assertEqual(updated.slug, 'new-slug')

    def test_update_rejects_an_invalid_manual_slug(self):
        tag = factories.tag('Routine')

        with self.assertRaises(ValidationError):
            update_blog_tag(
                tag=tag,
                validated_data={'slug': 'Bad Slug'},
                user=self.user,
            )

    def test_create_rejects_a_duplicate_name_case_insensitively(self):
        factories.tag('Routine')

        with self.assertRaises(ValidationError):
            create_blog_tag(
                validated_data={'name': 'routine'},
                user=self.user,
            )

    def test_update_rejects_a_name_another_tag_already_uses(self):
        factories.tag('Routine')
        tag = factories.tag('Tips')

        with self.assertRaises(ValidationError):
            update_blog_tag(
                tag=tag,
                validated_data={'name': 'routine'},
                user=self.user,
            )

    def test_update_accepts_the_tags_own_name(self):
        tag = factories.tag('Routine')

        updated = update_blog_tag(
            tag=tag,
            validated_data={'name': '  routine '},
            user=self.user,
        )

        self.assertEqual(updated.name, 'Routine')

    def test_update_rejects_a_slug_another_tag_already_uses(self):
        tag = factories.tag('Routine')
        factories.tag('Other')

        with self.assertRaises(ValidationError):
            update_blog_tag(
                tag=tag,
                validated_data={'slug': 'other'},
                user=self.user,
            )

    def test_sanitize_strips_disallowed_characters(self):
        self.assertEqual(
            sanitize_blog_tag_name(raw_name='sale #1'),
            'Sale 1',
        )

    def test_sanitize_strips_non_ascii_letters_without_transliterating(self):
        self.assertEqual(
            sanitize_blog_tag_name(raw_name='café'),
            'Caf',
        )

    def test_sanitize_keeps_an_already_appropriate_name(self):
        self.assertEqual(
            sanitize_blog_tag_name(raw_name='R&D (Labs) 2.0 +Extra'),
            'R&D (Labs) 2.0 +Extra',
        )

    def test_sanitize_raises_when_nothing_usable_remains(self):
        for raw_name in ['...', '@@@', '###']:
            with self.subTest(raw_name=raw_name):
                with self.assertRaises(ValidationError):
                    sanitize_blog_tag_name(raw_name=raw_name)


class BlogTagFixNameTests(TestCase):
    def setUp(self):
        self.user = factories.user('tag-editor')

    def test_fix_rewrites_a_name_with_disallowed_characters(self):
        tag = factories.tag('Sale #1', slug='sale')

        fixed = fix_blog_tag_name(tag=tag, user=self.user)

        self.assertEqual(fixed.name, 'Sale 1')
        self.assertEqual(fixed.slug, 'sale')
        self.assertEqual(fixed.updated_by, self.user)

    def test_fix_is_a_no_op_on_an_already_appropriate_name(self):
        tag = factories.tag('Routine')
        tag.updated_by = None
        tag.save(update_fields=['updated_by'])

        fixed = fix_blog_tag_name(tag=tag, user=self.user)

        self.assertEqual(fixed.name, 'Routine')
        self.assertIsNone(fixed.updated_by)

    def test_fix_raises_when_nothing_usable_remains(self):
        tag = factories.tag('...', slug='ellipsis')

        with self.assertRaises(ValidationError):
            fix_blog_tag_name(tag=tag, user=self.user)

        tag.refresh_from_db()
        self.assertEqual(tag.name, '...')

    def test_fix_raises_when_the_fixed_name_collides(self):
        factories.tag('Sale 1')
        tag = factories.tag('Sale #1', slug='sale-other')

        with self.assertRaises(ValidationError):
            fix_blog_tag_name(tag=tag, user=self.user)

        tag.refresh_from_db()
        self.assertEqual(tag.name, 'Sale #1')

    def test_fix_all_fixes_every_inappropriate_tag(self):
        factories.tag('Routine')
        factories.tag('Sale #1', slug='sale')
        factories.tag('wow!', slug='wow')

        result = fix_all_blog_tag_names(user=self.user)

        fixed_names = {item['new_name'] for item in result['fixed']}
        self.assertEqual(fixed_names, {'Sale 1', 'Wow'})
        self.assertEqual(result['skipped'], [])
        self.assertEqual(
            set(BlogTag.objects.values_list('name', flat=True)),
            {'Routine', 'Sale 1', 'Wow'},
        )

    def test_fix_all_reports_unfixable_tags_as_skipped(self):
        factories.tag('...', slug='ellipsis')
        factories.tag('Routine')

        result = fix_all_blog_tag_names(user=self.user)

        self.assertEqual(result['fixed'], [])
        self.assertEqual(len(result['skipped']), 1)
        self.assertEqual(result['skipped'][0]['name'], '...')

    def test_fix_all_reports_a_collision_as_skipped(self):
        factories.tag('Sale 1')
        factories.tag('Sale #1', slug='sale-other')

        result = fix_all_blog_tag_names(user=self.user)

        self.assertEqual(result['fixed'], [])
        self.assertEqual(len(result['skipped']), 1)
        self.assertEqual(result['skipped'][0]['name'], 'Sale #1')

    def test_fix_all_does_not_touch_already_appropriate_tags(self):
        factories.tag('Routine')

        result = fix_all_blog_tag_names(user=self.user)

        self.assertEqual(result['fixed'], [])
        self.assertEqual(result['skipped'], [])
        self.assertEqual(result['not_found'], [])

    def test_fix_all_scoped_by_id_touches_only_that_tag(self):
        bad = factories.tag('Sale #1', slug='sale')
        other_bad = factories.tag('wow!', slug='wow')

        result = fix_all_blog_tag_names(user=self.user, ids=[bad.id])

        self.assertEqual(
            [item['id'] for item in result['fixed']], [bad.id],
        )
        other_bad.refresh_from_db()
        self.assertEqual(other_bad.name, 'wow!')

    def test_fix_all_scoped_by_slug_touches_only_that_tag(self):
        bad = factories.tag('Sale #1', slug='sale')
        other_bad = factories.tag('wow!', slug='wow')

        result = fix_all_blog_tag_names(user=self.user, slugs=['sale'])

        self.assertEqual(
            [item['id'] for item in result['fixed']], [bad.id],
        )
        other_bad.refresh_from_db()
        self.assertEqual(other_bad.name, 'wow!')

    def test_fix_all_scoped_combines_ids_and_slugs(self):
        by_id = factories.tag('Sale #1', slug='sale')
        by_slug = factories.tag('wow!', slug='wow')
        untouched = factories.tag('yikes!', slug='yikes')

        result = fix_all_blog_tag_names(
            user=self.user,
            ids=[by_id.id],
            slugs=['wow'],
        )

        self.assertEqual(
            {item['id'] for item in result['fixed']},
            {by_id.id, by_slug.id},
        )
        untouched.refresh_from_db()
        self.assertEqual(untouched.name, 'yikes!')

    def test_fix_all_scoped_does_not_process_a_tag_twice(self):
        tag = factories.tag('Sale #1', slug='sale')

        result = fix_all_blog_tag_names(
            user=self.user,
            ids=[tag.id],
            slugs=['sale'],
        )

        self.assertEqual(len(result['fixed']), 1)

    def test_fix_all_scoped_reports_unmatched_ids_and_slugs(self):
        tag = factories.tag('Sale #1', slug='sale')

        result = fix_all_blog_tag_names(
            user=self.user,
            ids=[tag.id, 999],
            slugs=['ghost-slug'],
        )

        self.assertEqual(len(result['fixed']), 1)
        self.assertEqual(
            result['not_found'],
            [
                {'identifier': '999', 'type': 'id'},
                {'identifier': 'ghost-slug', 'type': 'slug'},
            ],
        )

    def test_fix_all_scoped_ignores_a_soft_deleted_tag(self):
        tag = factories.tag('Sale #1', slug='sale')
        tag.soft_delete()

        result = fix_all_blog_tag_names(user=self.user, ids=[tag.id])

        self.assertEqual(result['fixed'], [])
        self.assertEqual(
            result['not_found'],
            [{'identifier': str(tag.id), 'type': 'id'}],
        )
