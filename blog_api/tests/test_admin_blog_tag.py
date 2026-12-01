# blog_api/tests/test_admin_blog_tag.py
from django.test import TestCase

from blog_api import admin as blog_admin
from blog_api.models import BlogTag
from blog_api.tests import factories


TAGS_ADD_URL = '/admin/blog_api/blogtag/add/'


def tag_delete_url(tag):
    return f'/admin/blog_api/blogtag/{tag.pk}/delete/'


class BlogTagAdminFormTests(TestCase):
    def build_form(self, data, instance=None):
        return blog_admin.BlogTagAdminForm(data=data, instance=instance)

    def test_it_normalizes_the_name(self):
        form = self.build_form({'name': '  seo   tips '})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['name'], 'Seo Tips')

    def test_it_rejects_an_empty_name(self):
        form = self.build_form({'name': '   '})

        self.assertFalse(form.is_valid())
        self.assertIn('name', form.errors)

    def test_it_rejects_decorative_characters(self):
        form = self.build_form({'name': 'sale #1'})

        self.assertFalse(form.is_valid())
        self.assertIn('name', form.errors)

    def test_it_rejects_a_duplicate_name_case_insensitively(self):
        factories.tag('Routine')

        form = self.build_form({'name': 'routine'})

        self.assertFalse(form.is_valid())
        self.assertIn('name', form.errors)

    def test_it_accepts_the_tags_own_name_on_update(self):
        tag = factories.tag('Routine')

        form = self.build_form({'name': 'Routine'}, instance=tag)

        self.assertTrue(form.is_valid(), form.errors)

    def test_it_rejects_a_name_another_tag_already_uses(self):
        factories.tag('Routine')
        other = factories.tag('Tips')

        form = self.build_form({'name': 'routine'}, instance=other)

        self.assertFalse(form.is_valid())
        self.assertIn('name', form.errors)


class BlogTagAdminViewTests(TestCase):
    def setUp(self):
        self.client.force_login(factories.superuser())

    def test_add_normalizes_the_name_and_generates_the_slug(self):
        response = self.client.post(
            TAGS_ADD_URL,
            {'name': '  seo   tips ', 'is_active': 'on'},
        )

        self.assertEqual(response.status_code, 302)
        tag = BlogTag.objects.get()
        self.assertEqual(tag.name, 'Seo Tips')
        self.assertEqual(tag.slug, 'seo-tips')

    def test_add_rejects_a_raw_name(self):
        response = self.client.post(
            TAGS_ADD_URL,
            {'name': 'sale #1', 'is_active': 'on'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(BlogTag.objects.count(), 0)

    def test_add_rejects_a_duplicate_name_case_insensitively(self):
        factories.tag('Routine')

        response = self.client.post(
            TAGS_ADD_URL,
            {'name': 'routine', 'is_active': 'on'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(BlogTag.objects.count(), 1)

    def test_delete_soft_deletes_an_unassigned_tag(self):
        tag = factories.tag('Routine')

        response = self.client.post(tag_delete_url(tag), {'post': 'yes'})

        self.assertEqual(response.status_code, 302)
        tag.refresh_from_db()
        self.assertFalse(tag.is_active)
        self.assertIsNotNone(tag.deleted_at)

    def test_delete_refuses_a_tag_assigned_to_a_post(self):
        tag = factories.tag('Routine')
        factories.post(tags=[tag])

        response = self.client.post(tag_delete_url(tag), {'post': 'yes'})

        self.assertEqual(response.status_code, 302)
        tag.refresh_from_db()
        self.assertTrue(tag.is_active)
        self.assertIsNone(tag.deleted_at)

    def test_bulk_delete_blocks_only_tags_assigned_to_a_post(self):
        free_tag = factories.tag('Routine')
        assigned_tag = factories.tag('Tips')
        factories.post(tags=[assigned_tag])

        response = self.client.post(
            '/admin/blog_api/blogtag/',
            {
                'action': 'delete_selected',
                '_selected_action': [free_tag.pk, assigned_tag.pk],
                'post': 'yes',
            },
        )

        self.assertEqual(response.status_code, 302)
        free_tag.refresh_from_db()
        assigned_tag.refresh_from_db()
        self.assertFalse(free_tag.is_active)
        self.assertTrue(assigned_tag.is_active)
