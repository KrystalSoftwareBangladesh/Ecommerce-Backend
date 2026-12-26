# blog_api/tests/test_seo_variables.py
from django.test import TestCase
from django.utils import timezone

from rest_framework.test import APITestCase

from blog_api.models import BlogPost
from blog_api.services import resolve_seo_variables
from blog_api.tests import factories
from meta_api.models import CompanySettings


class ResolveSeoVariablesTests(TestCase):
    def setUp(self):
        self.year = str(timezone.localdate().year)

    def test_site_name_comes_from_company_settings(self):
        CompanySettings.objects.create(
            pk=CompanySettings.SINGLETON_PK, name='Acme Store',
        )

        self.assertEqual(
            resolve_seo_variables('Mini UPS %sep% %sitename%'),
            'Mini UPS - Acme Store',
        )

    def test_site_name_falls_back_to_the_configured_company_name(self):
        with self.settings(INVOICE_COMPANY_NAME='Fallback Co'):
            self.assertEqual(
                resolve_seo_variables('%sitename%'), 'Fallback Co',
            )

    def test_year_variables_include_the_two_imported_typos(self):
        for variable in ('currentyear', 'surrentyear', 'curentyear'):
            self.assertEqual(
                resolve_seo_variables(f'Price in 2024 %{variable}%'),
                f'Price in 2024 {self.year}',
            )

    def test_spacing_is_tidied_and_unknown_variables_are_kept(self):
        self.assertEqual(
            resolve_seo_variables('  A  %currentyear%  %unknown% '),
            f'A {self.year} %unknown%',
        )

    def test_plain_text_and_empty_values_are_unchanged(self):
        self.assertEqual(
            resolve_seo_variables('Plain 50% off'), 'Plain 50% off',
        )
        self.assertEqual(resolve_seo_variables(''), '')
        self.assertIsNone(resolve_seo_variables(None))


class BlogPostSeoVariablesApiTests(APITestCase):
    def test_detail_resolves_variables_but_stores_them_unchanged(self):
        CompanySettings.objects.create(
            pk=CompanySettings.SINGLETON_PK, name='Acme Store',
        )
        post = factories.post(
            title='Solar Inverter',
            published=True,
            seo_title='Solar Inverter %currentyear% %sep% %sitename%',
            seo_description='Best prices in %currentyear%',
        )
        year = timezone.localdate().year

        response = self.client.get(f'/api/v1/blog/posts/{post.slug}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['seo_title'], f'Solar Inverter {year} - Acme Store',
        )
        self.assertEqual(
            response.data['seo_description'], f'Best prices in {year}',
        )
        stored = BlogPost.objects.get(pk=post.pk)
        self.assertEqual(
            stored.seo_title, 'Solar Inverter %currentyear% %sep% %sitename%',
        )
