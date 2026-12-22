# blog_api/services/blog_post.py
from django.db import transaction
from django.db.models import Count, F, Q
from django.utils import timezone

from rest_framework.exceptions import ValidationError

from blog_api.models import BlogPost, BlogPostStatus, BlogTag
from category_api.models import Category


def blog_posts_counted_for(user):
    """
    Blog posts a caller may count as "attached" to a tag or category.

    A caller holding `view_blogpost` sees drafts through the post API, so
    for them every active, non-deleted post counts (an editor must not
    mistake a tag used only by a draft for an unused one). Everyone else
    sees only published posts, so a draft must not show through a tag or
    category list either. Same gate as `BlogPostViewSet`.
    """
    queryset = BlogPost.objects.filter(
        is_active=True,
        deleted_at__isnull=True,
    )

    if user is not None and user.is_authenticated and user.has_perm(
        'blog_api.view_blogpost'
    ):
        return queryset

    return queryset.filter(status=BlogPostStatus.PUBLISHED)


@transaction.atomic
def create_blog_post(*, validated_data, user):
    """
    Create a blog post.

    Business Rules
    --------------
    - A new post is always a draft; `status` and `published_at` are not
      client input.
    - The author defaults to the user creating the post.
    - The slug is generated from the title on first save and never
      changes afterwards.
    """
    categories = validated_data.pop('categories', [])
    tags = validated_data.pop('tags', [])
    author = validated_data.pop('author', None) or user

    # Publication is a separate operation with its own permission, so
    # these never come from the caller however the data was assembled.
    validated_data.pop('status', None)
    validated_data.pop('published_at', None)

    post = BlogPost.objects.create(
        **validated_data,
        author=author,
        status=BlogPostStatus.DRAFT,
        published_at=None,
        created_by=user,
        updated_by=user,
    )

    post.categories.set(categories)
    post.tags.set(tags)

    return post


@transaction.atomic
def update_blog_post(*, post, validated_data, user):
    """
    Update a blog post.

    Business Rules
    --------------
    - Editing never changes the publication state: a published post stays
      published, a draft stays a draft.
    - The slug is immutable, so it is not accepted here.
    """
    has_categories = 'categories' in validated_data
    has_tags = 'tags' in validated_data

    categories = validated_data.pop('categories', None)
    tags = validated_data.pop('tags', None)

    validated_data.pop('status', None)
    validated_data.pop('published_at', None)

    for field, value in validated_data.items():
        setattr(post, field, value)

    post.updated_by = user
    post.save()

    if has_categories:
        post.categories.set(categories)

    if has_tags:
        post.tags.set(tags)

    return post


def delete_blog_post(*, post, user):
    """
    Soft delete a blog post, keeping the audit trail.
    """
    post.updated_by = user
    post.save(update_fields=['updated_by', 'updated_at'])

    post.soft_delete()

    return post


@transaction.atomic
def publish_blog_post(*, post, user):
    """
    Publish a draft post.

    Business Rules
    --------------
    - Only a draft can be published.
    - Publishing stamps `published_at` with the moment of publication.
    """
    if post.status == BlogPostStatus.PUBLISHED:
        raise ValidationError('This post is already published.')

    post.status = BlogPostStatus.PUBLISHED
    post.published_at = timezone.now()
    post.updated_by = user
    post.save(
        update_fields=[
            'status',
            'published_at',
            'updated_by',
            'updated_at',
        ]
    )

    return post


@transaction.atomic
def unpublish_blog_post(*, post, user):
    """
    Return a published post to draft.

    Business Rules
    --------------
    - Only a published post can be unpublished.
    - Unpublishing clears `published_at`; republishing stamps a new one.
    """
    if post.status != BlogPostStatus.PUBLISHED:
        raise ValidationError('This post is not published.')

    post.status = BlogPostStatus.DRAFT
    post.published_at = None
    post.updated_by = user
    post.save(
        update_fields=[
            'status',
            'published_at',
            'updated_by',
            'updated_at',
        ]
    )

    return post


def record_blog_post_view(*, post):
    """
    Increment the view counter of a blog post.

    Uses an atomic F() update so concurrent views are never lost.
    """
    BlogPost.objects.filter(pk=post.pk).update(
        view_count=F('view_count') + 1
    )
    post.refresh_from_db(fields=['view_count'])

    return post


@transaction.atomic
def add_blog_post_categories(*, post, category_ids, user):
    """
    Add categories to a blog post.

    Business Rules
    --------------
    - All categories must exist and be active.
    - Soft-deleted categories cannot be added.
    - Already mapped categories are skipped.
    - Existing category associations remain unchanged.
    - The operation is atomic.
    """

    categories = Category.objects.filter(
        id__in=category_ids,
        is_active=True,
        deleted_at__isnull=True,
    )

    categories_by_id = {
        category.id: category
        for category in categories
    }

    missing_category_ids = sorted(
        set(category_ids) - set(categories_by_id)
    )

    if missing_category_ids:
        raise ValidationError({
            "category_ids": (
                f"These category IDs do not exist or are inactive: "
                f"{missing_category_ids}"
            )
        })

    existing_category_ids = set(
        post.categories.filter(
            id__in=category_ids
        ).values_list('id', flat=True)
    )

    categories_to_add = [
        category
        for category in categories
        if category.id not in existing_category_ids
    ]

    if categories_to_add:
        post.categories.add(*categories_to_add)

        post.updated_by = user
        post.save(update_fields=['updated_by', 'updated_at'])

    return post


@transaction.atomic
def remove_blog_post_category(*, post, category_id, user):
    """
    Remove one category from a blog post.

    Business Rules
    --------------
    - The category must be mapped to the blog post.
    - Only one category is removed per operation.
    - Other category associations remain unchanged.
    """

    category = post.categories.filter(
        id=category_id,
    ).first()

    if not category:
        raise ValidationError({
            "category_id": (
                "This category is not associated with the blog post."
            )
        })

    post.categories.remove(category)

    post.updated_by = user
    post.save(update_fields=['updated_by', 'updated_at'])

    return post


def get_blog_categories_with_post_counts():
    """
    Categories carrying at least one published blog post.

    Business Rules
    --------------
    - Only published, active, non-deleted posts are counted, for every
      caller.
    - Categories without any such post are not returned.
    - Posts count only on their own categories; a parent category does
      not roll up its children's posts.
    - Busiest category first, then by name.
    """
    return Category.objects.filter(
        is_active=True,
        deleted_at__isnull=True,
    ).annotate(
        blog_post_count=Count(
            'blog_posts',
            filter=Q(
                blog_posts__status=BlogPostStatus.PUBLISHED,
                blog_posts__is_active=True,
                blog_posts__deleted_at__isnull=True,
            ),
        ),
    ).filter(
        blog_post_count__gt=0,
    ).order_by('-blog_post_count', 'name')


def get_most_viewed_blog_posts():
    """
    Published blog posts ranked by their view count.

    Business Rules
    --------------
    - Only published, active, non-deleted posts are returned, for every
      caller.
    - Highest `view_count` first; ties broken by newest id.
    """
    return BlogPost.objects.filter(
        status=BlogPostStatus.PUBLISHED,
        is_active=True,
        deleted_at__isnull=True,
    ).order_by('-view_count', '-id')


def get_blog_post_tags(*, post):
    """
    The tags attached to a blog post.

    Business Rules
    --------------
    - Inactive and soft-deleted tags are not returned.
    - Tags are ordered by name.
    """
    return post.tags.filter(
        is_active=True,
        deleted_at__isnull=True,
    ).order_by('name')


@transaction.atomic
def add_blog_post_tags(*, post, tag_ids, user):
    """
    Add tags to a blog post.

    Business Rules
    --------------
    - All tags must exist and be active.
    - Soft-deleted tags cannot be added.
    - Already mapped tags are skipped.
    - Existing tag associations remain unchanged.
    - The operation is atomic.
    """

    tags = BlogTag.objects.filter(
        id__in=tag_ids,
        is_active=True,
        deleted_at__isnull=True,
    )

    tags_by_id = {
        tag.id: tag
        for tag in tags
    }

    missing_tag_ids = sorted(
        set(tag_ids) - set(tags_by_id)
    )

    if missing_tag_ids:
        raise ValidationError({
            "tag_ids": (
                f"These tag IDs do not exist or are inactive: "
                f"{missing_tag_ids}"
            )
        })

    existing_tag_ids = set(
        post.tags.filter(
            id__in=tag_ids
        ).values_list('id', flat=True)
    )

    tags_to_add = [
        tag
        for tag in tags
        if tag.id not in existing_tag_ids
    ]

    if tags_to_add:
        post.tags.add(*tags_to_add)

        post.updated_by = user
        post.save(update_fields=['updated_by', 'updated_at'])

    return post


@transaction.atomic
def remove_blog_post_tag(*, post, tag_id, user):
    """
    Remove one tag from a blog post.

    Business Rules
    --------------
    - The tag must be mapped to the blog post.
    - Only one tag is removed per operation.
    - Other tag associations remain unchanged.
    """

    tag = post.tags.filter(
        id=tag_id,
    ).first()

    if not tag:
        raise ValidationError({
            "tag_id": (
                "This tag is not associated with the blog post."
            )
        })

    post.tags.remove(tag)

    post.updated_by = user
    post.save(update_fields=['updated_by', 'updated_at'])

    return post
