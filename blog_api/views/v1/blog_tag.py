# blog_api/views/v1/blog_tag.py
from django_filters.rest_framework import DjangoFilterBackend

from drf_spectacular.utils import (
    extend_schema, OpenApiParameter, OpenApiTypes,
)

from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import (
    CustomPermissionAccessMixin,
    ModelPermissionAccess,
    PublicReadPermissionMixin,
)

from blog_api.filters import BlogTagFilter
from blog_api.models import BlogTag
from blog_api.serializers import (
    BlogTagCountSerializer,
    BlogTagCreateSerializer,
    BlogTagDetailSerializer,
    BlogTagFixNamesResultSerializer,
    BlogTagListSerializer,
    BlogTagUpdateSerializer,
)
from blog_api.services import (
    delete_blog_tag,
    fix_all_blog_tag_names,
    fix_blog_tag_name,
    get_blog_tags_with_post_counts,
)


def _parse_csv_values(raw_values):
    """
    Flatten repeated and/or comma-separated query values into an
    ordered list of non-empty, deduplicated strings.
    """
    values = [
        value.strip()
        for item in raw_values
        for value in item.split(',')
        if value.strip()
    ]
    return list(dict.fromkeys(values))


def _parse_tag_ids(raw_values):
    """Return (ids, error_message) parsed from `ids` query values."""
    values = _parse_csv_values(raw_values)

    if not values:
        return None, None

    try:
        ids = [int(value) for value in values]

        if any(tag_id <= 0 for tag_id in ids):
            raise ValueError
    except ValueError:
        return None, 'Provide valid positive tag IDs.'

    return ids, None


@extend_schema(tags=["Blog"])
class BlogTagViewSet(
    CustomPermissionAccessMixin,
    PublicReadPermissionMixin,
    viewsets.ModelViewSet,
):
    """
    Blog tags.

    Publicly readable so a storefront can render a tag cloud; managing
    them is driven by Django model permissions.
    """
    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    public_actions = ["list", "retrieve", "counts"]
    custom_permissions = {
        "fix_name": "change_blogtag",
        "fix_names": "change_blogtag",
    }
    queryset = BlogTag.objects.filter(deleted_at__isnull=True)
    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        filters.OrderingFilter,
    ]
    filterset_class = BlogTagFilter
    search_fields = [
        'name',
        'slug',
    ]
    ordering_fields = [
        'name',
        'created_at',
        'id',
    ]
    ordering = ['name', 'id']

    def get_queryset(self):
        queryset = BlogTag.objects.filter(deleted_at__isnull=True)

        if self.action in self.public_actions:
            queryset = queryset.filter(is_active=True)

        return queryset.select_related('created_by', 'updated_by')

    def get_serializer_class(self):
        if self.action == 'list':
            return BlogTagListSerializer

        if self.action == 'create':
            return BlogTagCreateSerializer

        if self.action in ['update', 'partial_update']:
            return BlogTagUpdateSerializer

        return BlogTagDetailSerializer

    def _detail_response(self, tag, response_status):
        return Response(
            BlogTagDetailSerializer(
                tag,
                context=self.get_serializer_context(),
            ).data,
            status=response_status,
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tag = serializer.save()

        return self._detail_response(tag, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        tag = self.get_object()

        serializer = self.get_serializer(
            tag,
            data=request.data,
            partial=kwargs.pop('partial', False),
        )
        serializer.is_valid(raise_exception=True)
        tag = serializer.save()

        return self._detail_response(tag, status.HTTP_200_OK)

    def destroy(self, request, *args, **kwargs):
        tag = self.get_object()

        delete_blog_tag(tag=tag, user=request.user)

        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=["Blog"],
        request=None,
        responses={200: BlogTagCountSerializer(many=True)},
        description=(
            "Blog tags with the number of blog posts on each, busiest "
            "first. Only published, active, non-deleted posts are "
            "counted, and tags without any are omitted."
        ),
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="counts",
        filter_backends=[],
    )
    def counts(self, request):
        queryset = get_blog_tags_with_post_counts()

        page = self.paginate_queryset(queryset)

        if page is not None:
            serializer = BlogTagCountSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = BlogTagCountSerializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(
        tags=["Blog"],
        request=None,
        responses={200: BlogTagDetailSerializer},
        description=(
            "Rewrite this tag's name so it satisfies today's name "
            "rule, stripping any disallowed character. A no-op if "
            "the name already passes. Fails with 400 if nothing "
            "usable remains, or if the fixed name is already used "
            "by another tag."
        ),
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="fix-name",
        filter_backends=[],
        pagination_class=None,
    )
    def fix_name(self, request, pk=None):
        tag = self.get_object()

        fixed = fix_blog_tag_name(tag=tag, user=request.user)

        return self._detail_response(fixed, status.HTTP_200_OK)

    @extend_schema(
        tags=["Blog"],
        parameters=[
            OpenApiParameter(
                name="ids",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Comma-separated tag IDs (repeatable). Limits the "
                    "run to these tags instead of every tag."
                ),
            ),
            OpenApiParameter(
                name="slugs",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description=(
                    "Comma-separated tag slugs (repeatable), combined "
                    "with `ids` when both are given."
                ),
            ),
        ],
        request=None,
        responses={200: BlogTagFixNamesResultSerializer},
        description=(
            "Fix tag names in one pass. With neither `ids` nor "
            "`slugs`, every currently inappropriate tag is fixed "
            "(see `?inappropriate=true` on the list endpoint); with "
            "either, only the tags they identify are touched. A tag "
            "that cannot be fixed - nothing usable remains, or the "
            "fixed name collides with another tag - is reported "
            "under `skipped`, and an id or slug matching no tag is "
            "reported under `not_found`; neither aborts the rest of "
            "the run."
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="fix-names",
        filter_backends=[],
        pagination_class=None,
    )
    def fix_names(self, request):
        ids, error = _parse_tag_ids(request.query_params.getlist('ids'))

        if error:
            return Response(
                {'ids': [error]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        slugs = _parse_csv_values(
            request.query_params.getlist('slugs'),
        ) or None

        result = fix_all_blog_tag_names(
            user=request.user,
            ids=ids,
            slugs=slugs,
        )

        return Response(
            BlogTagFixNamesResultSerializer(result).data,
        )
