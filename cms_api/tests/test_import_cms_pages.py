import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from wagtail.models import Site

from cms_api.models import CmsPage


def item(legacy_id, slug, status="publish"):
    return {
        "legacy_id": legacy_id,
        "post_title": slug.title(),
        "post_name": slug,
        "post_status": status,
        "post_content": "<p>Hello</p>",
        "metadata": {},
    }


class ImportCmsPagesHomeIdTests(TestCase):
    """The home page is chosen with --home-id, never a fixed id."""

    def run_import(self, pages, *args):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pages.json"
            path.write_text(json.dumps(pages), encoding="utf-8")
            call_command(
                "import_cms_pages", str(path), *args,
                stdout=StringIO(),
            )

    def test_home_id_is_required(self):
        with self.assertRaises(CommandError):
            self.run_import([item(7, "home")])

    def test_unknown_home_id_fails_clearly(self):
        with self.assertRaises(CommandError) as ctx:
            self.run_import(
                [item(7, "home"), item(8, "about")], "--home-id", "5289",
            )

        self.assertIn("5289", str(ctx.exception))
        self.assertFalse(CmsPage.objects.exists())

    def test_the_given_id_becomes_the_site_root(self):
        self.run_import(
            [item(7, "home"), item(8, "about"), item(5289, "other")],
            "--home-id", "7",
        )

        site = Site.objects.get(hostname="localhost")
        home = CmsPage.objects.get(legacy_id=7)
        self.assertEqual(site.root_page_id, home.pk)
        self.assertEqual(
            CmsPage.objects.get(legacy_id=8).get_parent().pk, home.pk,
        )
        self.assertEqual(
            CmsPage.objects.get(legacy_id=5289).get_parent().pk, home.pk,
        )
