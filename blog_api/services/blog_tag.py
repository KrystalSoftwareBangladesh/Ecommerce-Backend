# blog_api/services/blog_tag.py
import re

from django.db import transaction
from django.db.models import Count, Q
from django.utils.text import slugify

from rest_framework.exceptions import ValidationError

from blog_api.models import BlogPostStatus, BlogTag


TAG_NAME_ALLOWED_RE = re.compile(r'\A[A-Za-z0-9 ()&.+-]+\Z')
TAG_NAME_DISALLOWED_CHAR_RE = re.compile(r'[^A-Za-z0-9 ()&.+-]')
TAG_SLUG_ALLOWED_RE = re.compile(r'\A[a-z0-9]+(?:-[a-z0-9]+)*\Z')


def normalize_blog_tag_name(*, raw_name):
    """
    Normalize and validate a blog tag name.

    Business Rules
    --------------
    - Surrounding whitespace is stripped and inner whitespace runs
      collapse to a single space.
    - The name is converted to Title Case.
    - Only English letters, digits, spaces and the characters
      `- & . + ( )` are allowed; decorative characters (`#`, `@`,
      `!`, ...) are rejected.
    - The name must carry at least one letter or digit.
    """
    name = ' '.join(str(raw_name or '').split())

    if not name:
        raise ValidationError('Tag name must not be empty.')

    if not TAG_NAME_ALLOWED_RE.match(name):
        raise ValidationError(
            'Tag name may contain only English letters, digits, '
            'spaces and the characters - & . + ( ).'
        )

    if not any(character.isalnum() for character in name):
        raise ValidationError(
            'Tag name must contain at least one letter or digit.'
        )

    return name.title()


def is_blog_tag_name_appropriate(*, name):
    """
    Whether a tag name, exactly as stored, still passes today's name
    rule.

    Business Rules
    --------------
    - Checks the name as given, without re-trimming or re-collapsing
      whitespace: a tag created before this rule existed - migrated
      data in particular, since `import_blog_tags` writes names
      straight from the legacy export - is judged on what it
      actually contains today, not on how it would be rewritten.
    - True only when every character is one this rule allows and the
      name carries at least one letter or digit; the same two
      conditions `normalize_blog_tag_name` enforces on input.
    """
    name = str(name or '')

    if not TAG_NAME_ALLOWED_RE.match(name):
        return False

    return any(character.isalnum() for character in name)


def sanitize_blog_tag_name(*, raw_name):
    """
    Repair a tag name so it satisfies today's name rule.

    Business Rules
    --------------
    - Every character outside the allowed set (see
      `TAG_NAME_ALLOWED_RE`) is removed outright, including
      non-ASCII letters; there is no transliteration ("café" becomes
      "Caf", not "Cafe").
    - What remains is trimmed, inner-whitespace-collapsed and
      title-cased exactly like `normalize_blog_tag_name`, which also
      means it raises the same `ValidationError` when nothing usable
      is left (no letter or digit survives) - callers treat that as
      the name being unfixable, not as a cue to invent a placeholder.
    """
    stripped = TAG_NAME_DISALLOWED_CHAR_RE.sub(
        '', str(raw_name or ''),
    )

    return normalize_blog_tag_name(raw_name=stripped)


@transaction.atomic
def fix_blog_tag_name(*, tag, user):
    """
    Rewrite one tag's name so it satisfies today's name rule.

    Business Rules
    --------------
    - A tag whose name already passes `is_blog_tag_name_appropriate`
      is returned unchanged; fixing is a no-op, not an error.
    - The new name comes from `sanitize_blog_tag_name`. A tag that
      cannot be sanitized into anything usable raises
      `ValidationError` and is left untouched.
    - A sanitized name identical, case-insensitively, to another
      tag's name also raises `ValidationError` and is left untouched
      - fixing one tag never merges it into another.
    - The slug is never touched: fixing the name, like renaming,
      never moves it.
    """
    if is_blog_tag_name_appropriate(name=tag.name):
        return tag

    try:
        fixed_name = sanitize_blog_tag_name(raw_name=tag.name)
    except ValidationError:
        raise ValidationError(
            f'Tag {tag.id} ("{tag.name}") could not be fixed: no '
            'letter or digit remains once disallowed characters are '
            'removed.'
        )

    if BlogTag.objects.filter(
        name__iexact=fixed_name,
    ).exclude(pk=tag.pk).exists():
        raise ValidationError(
            f'Tag {tag.id} ("{tag.name}") could not be fixed: '
            f'"{fixed_name}" is already used by another tag.'
        )

    tag.name = fixed_name
    tag.updated_by = user
    tag.save(update_fields=['name', 'updated_by', 'updated_at'])

    return tag


def fix_all_blog_tag_names(*, user, ids=None, slugs=None):
    """
    Fix inappropriate tag names in one pass.

    Business Rules
    --------------
    - With neither `ids` nor `slugs`, every non-deleted tag, active
      or not, is a candidate - the same set the authenticated tag
      endpoints already operate on.
    - With either, only the tags they identify are candidates. An id
      or slug matching no non-deleted tag is reported under
      `not_found` rather than silently ignored; matching both an id
      and a slug counts as the one tag, not two.
    - Each candidate tag is fixed independently (see
      `fix_blog_tag_name`); a tag already appropriate is left alone,
      and one that cannot be fixed is reported under `skipped`
      rather than aborting the tags already fixed before it.
    """
    candidates = BlogTag.objects.filter(deleted_at__isnull=True)
    not_found = []

    if ids is not None or slugs is not None:
        ids = ids or []
        slugs = slugs or []

        scoped = candidates.filter(Q(id__in=ids) | Q(slug__in=slugs))

        found_ids = set(scoped.values_list('id', flat=True))
        found_slugs = set(scoped.values_list('slug', flat=True))

        not_found = [
            {'identifier': str(tag_id), 'type': 'id'}
            for tag_id in ids
            if tag_id not in found_ids
        ] + [
            {'identifier': slug, 'type': 'slug'}
            for slug in slugs
            if slug not in found_slugs
        ]

        candidates = scoped

    fixed = []
    skipped = []

    for tag in candidates:
        if is_blog_tag_name_appropriate(name=tag.name):
            continue

        original_name = tag.name

        try:
            fix_blog_tag_name(tag=tag, user=user)
        except ValidationError as exc:
            detail = exc.detail
            reason = detail[0] if isinstance(detail, list) else detail
            skipped.append({
                'id': tag.id,
                'name': original_name,
                'reason': str(reason),
            })
            continue

        fixed.append({
            'id': tag.id,
            'old_name': original_name,
            'new_name': tag.name,
        })

    return {'fixed': fixed, 'skipped': skipped, 'not_found': not_found}


def generate_blog_tag_slug(*, name):
    """
    Generate a blog tag slug from a tag name.

    Business Rules
    --------------
    - Lowercase letters, digits and single hyphens only: special
      characters are removed, spaces and underscores become hyphens,
      and no leading, trailing or repeated hyphens remain.
    """
    slug = slugify(name.replace('_', ' '))

    if not slug:
        raise ValidationError(
            'A slug could not be generated from this tag name.'
        )

    return slug


def validate_blog_tag_slug(*, slug):
    """
    Validate a manually supplied blog tag slug.

    Business Rules
    --------------
    - Lowercase letters, digits and single hyphens only; no leading,
      trailing or repeated hyphens. The slug is taken as given and
      never rewritten.
    """
    value = str(slug or '').strip()

    if not TAG_SLUG_ALLOWED_RE.match(value):
        raise ValidationError(
            'Slug may contain only lowercase English letters, digits '
            'and single hyphens, with no leading, trailing or '
            'repeated hyphens.'
        )

    return value


@transaction.atomic
def create_blog_tag(*, validated_data, user):
    """
    Create a blog tag.

    Business Rules
    --------------
    - The name is normalized and validated first; see
      `normalize_blog_tag_name`.
    - The name must not be one another tag already uses, compared
      case-insensitively against the stored (normalized) names.
    - The slug is generated from the normalized name on first save.
    - `legacy_id` belongs to migration tooling and is not client input.
    """
    name = normalize_blog_tag_name(
        raw_name=validated_data['name'],
    )

    if BlogTag.objects.filter(name__iexact=name).exists():
        raise ValidationError(
            'A blog tag with this name already exists.'
        )

    validated_data = {**validated_data, 'name': name}

    return BlogTag.objects.create(
        **validated_data,
        created_by=user,
        updated_by=user,
    )


@transaction.atomic
def update_blog_tag(*, tag, validated_data, user):
    """
    Update a blog tag.

    Business Rules
    --------------
    - The name is normalized the same way as on create and must not be
      one another tag already uses, compared case-insensitively; the
      tag's own name is accepted.
    - Renaming never moves the slug. A slug is changed only when it is
      supplied explicitly (a manual edit), and then it must pass
      `validate_blog_tag_slug` and stay unique.
    """
    if 'name' in validated_data:
        name = normalize_blog_tag_name(
            raw_name=validated_data['name'],
        )

        if BlogTag.objects.filter(name__iexact=name).exclude(
            pk=tag.pk,
        ).exists():
            raise ValidationError(
                'A blog tag with this name already exists.'
            )

        validated_data['name'] = name

    if 'slug' in validated_data:
        slug = validate_blog_tag_slug(slug=validated_data['slug'])

        if BlogTag.objects.filter(slug=slug).exclude(pk=tag.pk).exists():
            raise ValidationError(
                'A blog tag with this slug already exists.'
            )

        validated_data['slug'] = slug

    for field, value in validated_data.items():
        setattr(tag, field, value)

    tag.updated_by = user
    tag.save()

    return tag


def delete_blog_tag(*, tag, user):
    """
    Soft delete a blog tag, keeping the audit trail.

    Business Rules
    --------------
    - A tag assigned to any blog post cannot be deleted; the post must
      be detached from the tag first.
    """
    if tag.posts.exists():
        raise ValidationError(
            'This tag is assigned to one or more blog posts and '
            'cannot be deleted.'
        )

    tag.updated_by = user
    tag.save(update_fields=['updated_by', 'updated_at'])

    tag.soft_delete()

    return tag


def get_blog_tags_with_post_counts():
    """
    Tags carrying at least one published blog post.

    Business Rules
    --------------
    - Only published, active, non-deleted posts are counted, for every
      caller.
    - Tags without any such post are not returned.
    - Busiest tag first, then by name.
    """
    return BlogTag.objects.filter(
        is_active=True,
        deleted_at__isnull=True,
    ).annotate(
        blog_post_count=Count(
            'posts',
            filter=Q(
                posts__status=BlogPostStatus.PUBLISHED,
                posts__is_active=True,
                posts__deleted_at__isnull=True,
            ),
        ),
    ).filter(
        blog_post_count__gt=0,
    ).order_by('-blog_post_count', 'name')
