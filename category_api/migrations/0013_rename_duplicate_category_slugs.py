"""
Make every category slug unique (ignoring case) before 0014 adds the
constraint.

In each group of categories sharing a slug, the oldest (created_at, then id)
keeps it. Every later one becomes ``<parent-slug>-<slug>``; when it has no
parent, or that slug is taken too, ``-2``, ``-3``, ... is appended until it
is unique. A blank slug is rebuilt from the category name the same way.
Deleted categories take part too, since the constraint covers them.

Each rename is printed, because the storefront URL of a renamed category
changes. The renames are not reversed on rollback.
"""
from collections import defaultdict

from django.db import migrations
from django.utils.text import slugify

MAX_SLUG_LENGTH = 255


def _unique(base, taken):
    base = base[:MAX_SLUG_LENGTH]
    if base not in taken:
        return base
    counter = 2
    while True:
        suffix = f"-{counter}"
        candidate = f"{base[:MAX_SLUG_LENGTH - len(suffix)]}{suffix}"
        if candidate not in taken:
            return candidate
        counter += 1


def plan_slug_renames(rows):
    """
    Return ``[(id, old_slug, new_slug), ...]`` for ``rows`` (dicts with id,
    name, slug and parent_id), which must be ordered oldest first.
    """
    original_slugs = {row["id"]: row["slug"] for row in rows}
    taken = {row["slug"].lower() for row in rows if row["slug"]}

    groups = defaultdict(list)
    for row in rows:
        if row["slug"] is None:
            continue
        groups[row["slug"].lower()].append(row)

    renames = []
    for key, members in groups.items():
        # A blank slug is never kept: it cannot serve as a URL.
        to_rename = members if key == "" else members[1:]
        for row in to_rename:
            slug = row["slug"].lower() or slugify(row["name"]) or "category"
            parent_slug = (original_slugs.get(row["parent_id"]) or "").lower()
            base = f"{parent_slug}-{slug}" if parent_slug else slug
            new_slug = _unique(base, taken)
            taken.add(new_slug)
            renames.append((row["id"], row["slug"], new_slug))

    return renames


def rename_duplicate_slugs(apps, schema_editor):
    Category = apps.get_model("category_api", "Category")

    rows = list(
        Category.objects.order_by("created_at", "id").values(
            "id", "name", "slug", "parent_id"
        )
    )
    renames = plan_slug_renames(rows)

    for category_id, old_slug, new_slug in renames:
        Category.objects.filter(pk=category_id).update(slug=new_slug)

    if renames:
        print(f"\n  Renamed {len(renames)} duplicate category slug(s):")
        for category_id, old_slug, new_slug in renames:
            print(f"    #{category_id}: {old_slug!r} -> {new_slug!r}")


class Migration(migrations.Migration):

    dependencies = [
        ("category_api", "0012_alter_category_table"),
    ]

    operations = [
        migrations.RunPython(
            rename_duplicate_slugs, migrations.RunPython.noop
        ),
    ]
