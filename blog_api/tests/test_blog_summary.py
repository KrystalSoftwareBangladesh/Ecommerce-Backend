from django.test import SimpleTestCase
from rest_framework.test import APITestCase

from blog_api.services.blog_summary import (
    CARD_SUMMARY_LENGTH,
    build_card_summary,
)
from blog_api.tests import factories

POSTS_URL = '/api/v1/blog/posts/'


class BuildCardSummaryTests(SimpleTestCase):
    def test_the_posts_own_summary_wins(self):
        self.assertEqual(
            build_card_summary('  Own   summary ', '<p>Content</p>'),
            'Own summary',
        )

    def test_empty_summary_falls_back_to_the_content_without_html(self):
        self.assertEqual(
            build_card_summary(
                '',
                '<h2>Title</h2><p>Fast &amp; quiet.</p>'
                '<script>x()</script>',
            ),
            'Title Fast & quiet.',
        )

    def test_short_content_is_returned_whole_without_an_ellipsis(self):
        self.assertEqual(build_card_summary('', '<p>Short</p>'), 'Short')

    def test_long_content_is_cut_at_a_word_boundary_within_the_limit(self):
        content = '<p>' + ' '.join(['wordy'] * 100) + '</p>'

        result = build_card_summary('', content)

        self.assertLessEqual(len(result), CARD_SUMMARY_LENGTH)
        self.assertTrue(result.endswith('\u2026'))
        self.assertEqual(result[:-1].split(' ')[-1], 'wordy')

    def test_a_long_unbroken_word_is_cut_at_the_limit(self):
        result = build_card_summary('', 'x' * 500)

        self.assertEqual(len(result), CARD_SUMMARY_LENGTH)
        self.assertTrue(result.endswith('\u2026'))

    def test_empty_everything_is_an_empty_string(self):
        self.assertEqual(build_card_summary('', ''), '')
        self.assertEqual(build_card_summary(None, None), '')


class CardSummaryApiTests(APITestCase):
    def test_the_list_carries_the_summary_or_the_content_fallback(self):
        factories.post(
            title='Has summary', summary='Own text',
            content='<p>Ignored body</p>', published=True,
        )
        factories.post(
            title='No summary', content='<p>Body text here</p>',
            published=True,
        )

        response = self.client.get(POSTS_URL)

        self.assertEqual(response.status_code, 200)
        by_title = {p['title']: p for p in response.data['results']}
        self.assertEqual(by_title['Has summary']['card_summary'], 'Own text')
        self.assertEqual(by_title['Has summary']['summary'], 'Own text')
        self.assertEqual(
            by_title['No summary']['card_summary'], 'Body text here',
        )
        self.assertEqual(by_title['No summary']['summary'], '')
        self.assertNotIn('content', by_title['No summary'])
