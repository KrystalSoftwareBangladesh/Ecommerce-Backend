# category_api/views/category.py
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiTypes,
    extend_schema,
    extend_schema_view,
)
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import (
    Prefetch, Exists, OuterRef, Count, Q, F, Subquery, IntegerField,
)
from django.db.models.functions import Coalesce

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.exceptions import (
    ValidationError, NotFound, PermissionDenied,
)
from rest_framework.parsers import (
    FormParser,
    MultiPartParser,
)

from EcommerceBackend.core.permission import (
    CustomPermissionAccessMixin,
    PublicReadPermissionMixin,
)

from category_api.models import Category
from category_api.serializers import (
    CategorySerializer, CategoryCreateSerializer, CategoryUpdateSerializer,
    CategoryDetailsSerializer, CategoryListSerializer,
    CategoryNavigationSerializer, CategoryStatisticsSerializer,
    CategoryBulkMenuUpdateSerializer, CategoryBulkMenuUpdateResponseSerializer,
    CategoryBulkDeleteSerializer, CategoryBulkDeleteResponseSerializer,
    CategoryPathSerializer, CategoryPathResponseSerializer,
    CategoryPriceRangeSerializer, CategoryCountsSerializer,
    FeaturedIconUploadSerializer,
    FeaturedCategorySerializer, FeaturedCategoryReorderSerializer,
)
from product_api.models import Product
from category_api.services import (
    get_category_price_range, delete_category, bulk_delete_categories,
    upload_featured_category_icon,
    mark_category_as_featured, remove_category_from_featured,
    reorder_featured_categories, remove_featured_category_icon,
    get_cached_category_navigation, set_cached_category_navigation,
    invalidate_category_navigation_cache,
)
from category_api.filters import CategoryFilter


CATEGORY_LOOKUP_PARAMETER = OpenApiParameter(
    name="id",
    type=OpenApiTypes.STR,
    location=OpenApiParameter.PATH,
    description="Category ID or slug",
)


@extend_schema(tags=["Categories"])
@extend_schema_view(
    retrieve=extend_schema(
        parameters=[CATEGORY_LOOKUP_PARAMETER],
    )
)
class CategoryViewSet(
    CustomPermissionAccessMixin,
    PublicReadPermissionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated]
    public_actions = PublicReadPermissionMixin.public_actions + [
        "roots",
        "children",
        "path",
        "price_range",
        "featured",
    ]
    # Every write needs Django model permissions (issue #835); without an
    # entry here an action falls back to plain `IsAuthenticated`, which any
    # self-registered customer satisfies. Reads stay as they are.
    custom_permissions = {
        "create": "add_category",
        "update": "change_category",
        "partial_update": "change_category",
        "destroy": "delete_category",
        "bulk_delete": "delete_category",
        "reorder": "change_category",
        "reorder_featured": "change_category",
        "featured_icon": "change_category",
        "remove_featured_icon": "change_category",
        "mark_as_menu": "mark_category_as_menu",
        "remove_from_menu": "remove_category_from_menu",
        "mark_as_featured": "mark_category_as_featured",
        "remove_from_featured": "remove_category_from_featured",
    }
    serializer_class = CategorySerializer
    queryset = Category.objects.filter(
        deleted_at__isnull=True
    )

    filter_backends = [
        DjangoFilterBackend,
        SearchFilter,
        OrderingFilter,
    ]

    filterset_class = CategoryFilter
    # lookup_field = "slug"
    lookup_field = "id"
    lookup_url_kwarg = "id"
    lookup_value_regex = r"[^/]+"

    search_fields = [
        "name",
        "slug",
    ]
    ordering_fields = [
        "display_order",
        "name",
    ]
    ordering = ["display_order", "name"]

    def get_object(self):
        lookup_value = self.kwargs[
            self.lookup_url_kwarg or self.lookup_field
        ]

        queryset = self.filter_queryset(self.get_queryset())

        if lookup_value.isdigit():
            obj = get_object_or_404(
                queryset,
                pk=int(lookup_value),
            )
        else:
            obj = get_object_or_404(
                queryset,
                slug=lookup_value,
            )

        self.check_object_permissions(self.request, obj)

        return obj

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action == "retrieve":
            children_qs = Category.objects.filter(
                deleted_at__isnull=True
            )

            return qs.prefetch_related(
                Prefetch(
                    "subcategories",
                    queryset=children_qs,
                )
            )

        return qs

    def get_serializer_class(self):
        if self.action == "list":
            return CategoryListSerializer
        if self.action == "retrieve":
            return CategoryDetailsSerializer
        if self.action == "create":
            return CategoryCreateSerializer
        if self.action in ["update", "partial_update"]:
            return CategoryUpdateSerializer

        return CategorySerializer

    def _require_menu_permission(self, show_in_menu):
        """
        Changing the menu flag needs the same dedicated permission as the
        single mark/remove actions, whichever endpoint it comes through
        (create, update or bulk), so `add_category`/`change_category`
        alone cannot be used to bypass it.
        """
        codename = (
            "mark_category_as_menu" if show_in_menu
            else "remove_category_from_menu"
        )
        if not self.request.user.has_perm(f"category_api.{codename}"):
            raise PermissionDenied(
                "You do not have permission to "
                + ("add categories to" if show_in_menu else "remove "
                   "categories from")
                + " the menu."
            )

    def perform_create(self, serializer):
        if serializer.validated_data.get("show_in_menu"):
            self._require_menu_permission(True)
        super().perform_create(serializer)
        invalidate_category_navigation_cache()

    def perform_update(self, serializer):
        if "show_in_menu" in serializer.validated_data:
            new_value = serializer.validated_data["show_in_menu"]
            if bool(new_value) != bool(serializer.instance.show_in_menu):
                self._require_menu_permission(bool(new_value))
        super().perform_update(serializer)
        invalidate_category_navigation_cache()

    def destroy(self, request, *args, **kwargs):
        category = self.get_object()
        delete_category(category=category)
        invalidate_category_navigation_cache()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _get_category_ids_from_params(self, queryset):
        ids = self.request.query_params.get("ids")
        slugs = self.request.query_params.get("slugs")

        category_ids = set()

        if ids:
            try:
                category_ids.update(
                    int(value.strip())
                    for value in ids.split(",")
                    if value.strip()
                )
            except ValueError:
                raise ValidationError({
                    "ids": "IDs must be comma-separated integers."
                })

        if slugs:
            slug_values = [
                value.strip()
                for value in slugs.split(",")
                if value.strip()
            ]

            category_ids.update(
                queryset.filter(
                    slug__in=slug_values
                ).values_list("id", flat=True)
            )

        return category_ids

    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    def _set_show_in_menu(self, category, show_in_menu):
        if category.show_in_menu != show_in_menu:
            category.show_in_menu = show_in_menu
            category.updated_by = self.request.user

            category.save(update_fields=[
                "show_in_menu",
                "updated_by",
                "updated_at",
            ])

        serializer = CategoryDetailsSerializer(
            category,
            context=self.get_serializer_context(),
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Categories"],
        parameters=[CATEGORY_LOOKUP_PARAMETER],
        request=None,
        responses={200: CategoryDetailsSerializer},
        description="Mark a category to be shown in the navigation menu.",
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="mark-as-menu",
    )
    def mark_as_menu(self, request, id=None):
        return self._set_show_in_menu(self.get_object(), True)

    @extend_schema(
        tags=["Categories"],
        parameters=[CATEGORY_LOOKUP_PARAMETER],
        request=None,
        responses={200: CategoryDetailsSerializer},
        description="Remove a category from the navigation menu.",
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="remove-from-menu",
    )
    def remove_from_menu(self, request, id=None):
        return self._set_show_in_menu(self.get_object(), False)

    @extend_schema(
        tags=["Categories"],
        summary="Category summary",
        filters=False,
        responses={200: CategoryStatisticsSerializer},
        description=(
            "Category counts grouped by hierarchy and menu visibility."
        ),
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="summary",
    )
    def summary(self, request):
        statistics = Category.objects.filter(
            deleted_at__isnull=True,
        ).aggregate(
            total_categories=Count("id"),
            root_categories=Count(
                "id",
                filter=Q(parent__isnull=True),
            ),
            sub_categories=Count(
                "id",
                filter=Q(parent__isnull=False),
            ),
            menu_categories=Count(
                "id",
                filter=Q(show_in_menu=True, parent__isnull=True),
            ),
            sub_menu_categories=Count(
                "id",
                filter=Q(show_in_menu=True, parent__isnull=False),
            ),
        )

        serializer = CategoryStatisticsSerializer(statistics)

        return Response(serializer.data)

    @extend_schema(
        tags=["Categories"],
        parameters=[
            OpenApiParameter(
                name="ids",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Comma-separated category IDs.",
            ),
            OpenApiParameter(
                name="slugs",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Comma-separated category slugs.",
            ),
            OpenApiParameter(
                name="is_menu",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter categories by storefront menu visibility.",
            ),
        ],
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="roots",
    )
    def roots(self, request):
        cached_data = get_cached_category_navigation(
            action="roots",
            query_params=request.query_params,
        )
        if cached_data is not None:
            return Response(cached_data)

        children_exists = Category.objects.filter(
            parent_id=OuterRef("pk"),
            deleted_at__isnull=True,
        )

        queryset = Category.objects.filter(
            deleted_at__isnull=True,
            parent__isnull=True,
        ).annotate(
            has_children=Exists(children_exists)
        )

        ids = request.query_params.get("ids")
        slugs = request.query_params.get("slugs")
        if ids or slugs:
            category_ids = self._get_category_ids_from_params(queryset)
            queryset = queryset.filter(id__in=category_ids)

        is_menu = request.query_params.get("is_menu")
        if is_menu == "true":
            queryset = queryset.filter(show_in_menu=True)
        elif is_menu == "false":
            queryset = queryset.filter(show_in_menu=False)

        queryset = queryset.order_by(
            "display_order",
            "name",
            "id",
        )

        page = self.paginate_queryset(queryset)

        if page is not None:
            serializer = CategoryNavigationSerializer(
                page,
                many=True,
                context=self.get_serializer_context(),
            )
            response = self.get_paginated_response(serializer.data)
        else:
            serializer = CategoryNavigationSerializer(
                queryset,
                many=True,
                context=self.get_serializer_context(),
            )
            response = Response(serializer.data)

        set_cached_category_navigation(
            action="roots",
            query_params=request.query_params,
            data=response.data,
        )

        return response

    @extend_schema(
        tags=["Categories"],
        parameters=[
            OpenApiParameter(
                name="ids",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Comma-separated parent category IDs.",
            ),
            OpenApiParameter(
                name="slugs",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Comma-separated parent category slugs.",
            ),
            OpenApiParameter(
                name="is_menu",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter categories by storefront menu visibility.",
            ),
        ],
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="children",
    )
    def children(self, request):
        cached_data = get_cached_category_navigation(
            action="children",
            query_params=request.query_params,
        )
        if cached_data is not None:
            return Response(cached_data)

        parent_queryset = Category.objects.filter(
            deleted_at__isnull=True,
        )

        parent_ids = self._get_category_ids_from_params(
            parent_queryset
        )

        if not parent_ids:
            raise ValidationError({
                "detail": "At least one category ID or slug is required."
            })

        children_exists = Category.objects.filter(
            parent_id=OuterRef("pk"),
            deleted_at__isnull=True,
        )

        queryset = Category.objects.filter(
            deleted_at__isnull=True,
            parent_id__in=parent_ids,
        ).annotate(
            has_children=Exists(children_exists)
        ).order_by(
            "parent_id",
            "display_order",
            "name",
            "id",
        )

        is_menu = request.query_params.get("is_menu")
        if is_menu == "true":
            queryset = queryset.filter(show_in_menu=True)
        elif is_menu == "false":
            queryset = queryset.filter(show_in_menu=False)

        serializer = CategoryNavigationSerializer(
            queryset,
            many=True,
            context=self.get_serializer_context(),
        )

        set_cached_category_navigation(
            action="children",
            query_params=request.query_params,
            data=serializer.data,
        )

        return Response(serializer.data)

    def _apply_bulk_filters(self, queryset, filters):
        is_parent = filters.get("is_parent")
        is_menu = filters.get("is_menu")
        is_active = filters.get("is_active")
        search = filters.get("search")

        if is_parent is True:
            queryset = queryset.filter(parent__isnull=True)
        elif is_parent is False:
            queryset = queryset.filter(parent__isnull=False)

        if is_menu is True:
            queryset = queryset.filter(show_in_menu=True)
        elif is_menu is False:
            queryset = queryset.filter(show_in_menu=False)

        if is_active is not None:
            queryset = queryset.filter(is_active=is_active)

        if search:
            queryset = queryset.filter(
                Q(name__icontains=search)
                | Q(description__icontains=search)
            )

        return queryset

    @extend_schema(
        tags=["Categories"],
        request=CategoryBulkDeleteSerializer,
        responses={200: CategoryBulkDeleteResponseSerializer},
        description=(
            "Delete several categories under the same rule as a single "
            "delete: a category that is featured, or still has active "
            "subcategories, products, blog posts, suppliers or System "
            "Builder step mappings, is skipped and reported with every "
            "reason; the rest are soft-deleted. Children are handled "
            "before their parents, so a parent selected together with all "
            "of its deletable children is deleted too. With "
            "`dry_run: true` nothing is deleted and the response shows what "
            "would happen. At most 100 ids per request."
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="bulk-delete",
        filter_backends=[],
        pagination_class=None,
    )
    def bulk_delete(self, request):
        serializer = CategoryBulkDeleteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        dry_run = serializer.validated_data["dry_run"]

        result = bulk_delete_categories(
            ids=serializer.validated_data["ids"],
            dry_run=dry_run,
        )

        if result["deleted"] and not dry_run:
            invalidate_category_navigation_cache()

        result.update(
            dry_run=dry_run,
            deleted_count=len(result["deleted"]),
            skipped_count=len(result["skipped"]),
        )
        return Response(
            CategoryBulkDeleteResponseSerializer(result).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Categories"],
        request=CategoryBulkMenuUpdateSerializer,
        responses={
            200: CategoryBulkMenuUpdateResponseSerializer,
        },
        description=(
            "Bulk update storefront menu visibility for multiple categories. "
            "Categories can be identified by IDs, slugs, or both."
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="bulk-menu-update",
    )
    def bulk_menu_update(self, request):
        serializer = CategoryBulkMenuUpdateSerializer(
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)

        ids = serializer.validated_data.get("ids", [])
        slugs = serializer.validated_data.get("slugs", [])
        select_all = serializer.validated_data.get("select_all", False)
        filters = serializer.validated_data.get("filters", {})
        show_in_menu = serializer.validated_data["show_in_menu"]
        self._require_menu_permission(show_in_menu)

        queryset = Category.objects.filter(
            deleted_at__isnull=True,
        )

        if select_all:
            # Update all categories matching the provided filters.
            queryset = self._apply_bulk_filters(
                queryset,
                filters,
            )
        else:
            # Update only explicitly selected categories.
            selection_filter = Q()
            if ids:
                selection_filter |= Q(id__in=ids)
            if slugs:
                selection_filter |= Q(slug__in=slugs)

            queryset = queryset.filter(selection_filter)

        updated_count = queryset.update(
            show_in_menu=show_in_menu,
            updated_by=request.user,
        )

        response_data = {
            "updated_count": updated_count,
            "show_in_menu": show_in_menu,
        }

        return Response(
            CategoryBulkMenuUpdateResponseSerializer(
                response_data,
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Categories"],
        parameters=[CATEGORY_LOOKUP_PARAMETER],
        request={
            "application/json": {
                "type": "object",
                "properties": {
                    "display_order": {
                        "type": "integer",
                        "minimum": 1,
                    },
                },
                "required": ["display_order"],
            }
        },
        responses={200: CategoryDetailsSerializer},
        description="Update the display order of a category.",
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="reorder",
    )
    def reorder(self, request, id=None):
        category = self.get_object()

        try:
            new_order = int(request.data.get("display_order"))
        except (TypeError, ValueError):
            raise ValidationError({
                "display_order": "Display order must be an integer."
            })

        if new_order < 1:
            raise ValidationError({
                "display_order": "Display order must be greater than 0."
            })

        with transaction.atomic():
            siblings = Category.objects.filter(
                deleted_at__isnull=True,
                parent_id=category.parent_id,
            )

            sibling_count = siblings.exclude(
                pk=category.pk,
            ).count() + 1

            if new_order > sibling_count:
                new_order = sibling_count

            current_order = category.display_order

            if current_order == new_order:
                return Response(
                    CategoryDetailsSerializer(
                        category,
                        context=self.get_serializer_context(),
                    ).data,
                    status=status.HTTP_200_OK,
                )

            if new_order < current_order:
                siblings.filter(
                    display_order__gte=new_order,
                    display_order__lt=current_order,
                ).update(
                    display_order=F("display_order") + 1,
                )

            else:
                siblings.filter(
                    display_order__gt=current_order,
                    display_order__lte=new_order,
                ).update(
                    display_order=F("display_order") - 1,
                )

            category.display_order = new_order
            category.updated_by = request.user

            category.save(
                update_fields=[
                    "display_order",
                    "updated_by",
                    "updated_at",
                ]
            )

        return Response(
            CategoryDetailsSerializer(
                category,
                context=self.get_serializer_context(),
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        tags=["Categories"],
        summary="Get category path",
        filters=False,
        parameters=[
            OpenApiParameter(
                name="id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Category ID.",
            ),
            OpenApiParameter(
                name="slug",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Category slug.",
            ),
        ],
        responses={
            200: CategoryPathResponseSerializer,
        },
        description=(
            "Return the complete category hierarchy path from the root "
            "category to the requested category."
        ),
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="path",
        filter_backends=[],
        pagination_class=None,
    )
    def path(self, request):
        category_id = request.query_params.get("id")
        slug = request.query_params.get("slug")

        if not category_id and not slug:
            raise ValidationError({
                "detail": "Either id or slug is required."
            })

        if category_id and slug:
            raise ValidationError({
                "detail": "Provide either id or slug, not both."
            })

        queryset = Category.objects.filter(
            deleted_at__isnull=True,
        )

        if category_id:
            try:
                category = queryset.get(id=category_id)
            except Category.DoesNotExist:
                raise NotFound("Category not found.")
        else:
            categories = queryset.filter(slug=slug)

            if not categories.exists():
                raise NotFound("Category not found.")

            if categories.count() > 1:
                raise ValidationError({
                    "slug": (
                        "This slug matches multiple categories. "
                        "Use the category ID instead."
                    )
                })

            category = categories.first()

        path = []

        current = category

        while current:
            path.append(current)
            current = current.parent

        path.reverse()

        serializer = CategoryPathSerializer(
            path,
            many=True,
            context=self.get_serializer_context(),
        )

        return Response({
            "path": serializer.data,
        })

    @extend_schema(
        tags=["Categories"],
        summary="Category counts",
        filters=False,
        parameters=[
            OpenApiParameter(
                name="ids",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Comma-separated category IDs.",
            ),
            OpenApiParameter(
                name="slugs",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Comma-separated category slugs.",
            ),
        ],
        responses={200: CategoryCountsSerializer(many=True)},
        description=(
            "Active product count and direct-subcategory count (not "
            "soft-deleted, matching has_children) for a batch of "
            "categories. A category with none of either still appears, "
            "with both counts at 0; an unknown ID or slug is silently "
            "dropped."
        ),
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="counts",
        filter_backends=[],
        pagination_class=None,
    )
    def counts(self, request):
        base_queryset = Category.objects.filter(deleted_at__isnull=True)
        category_ids = self._get_category_ids_from_params(base_queryset)

        if not category_ids:
            raise ValidationError({
                "detail": "At least one category ID or slug is required."
            })

        # Product.categories is many-to-many: a plain
        # annotate(Count('products')) would join and multiply rows for a
        # category whose products also carry other joined relations,
        # inflating the count. A correlated Subquery avoids that fan-out,
        # the same way has_children uses Exists() instead of a join.
        product_count_subquery = Product.objects.filter(
            categories=OuterRef("pk"),
            is_active=True,
            deleted_at__isnull=True,
        ).order_by().values("categories").annotate(
            count=Count("id", distinct=True),
        ).values("count")

        subcategory_count_subquery = Category.objects.filter(
            parent_id=OuterRef("pk"),
            deleted_at__isnull=True,
        ).order_by().values("parent").annotate(
            count=Count("id"),
        ).values("count")

        queryset = Category.objects.filter(
            id__in=category_ids,
            deleted_at__isnull=True,
        ).annotate(
            product_count=Coalesce(
                Subquery(product_count_subquery, output_field=IntegerField()),
                0,
            ),
            subcategory_count=Coalesce(
                Subquery(
                    subcategory_count_subquery, output_field=IntegerField(),
                ),
                0,
            ),
        ).values("id", "product_count", "subcategory_count")

        serializer = CategoryCountsSerializer(queryset, many=True)

        return Response(serializer.data)

    @extend_schema(
        tags=["Categories"],
        summary="Category price range",
        filters=False,
        parameters=[CATEGORY_LOOKUP_PARAMETER],
        responses={200: CategoryPriceRangeSerializer},
        description=(
            "Return the minimum and maximum selling price of the active "
            "products belonging to the selected category or any of its "
            "descendants. Both prices are null when the category has no "
            "eligible product."
        ),
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="price-range",
        filter_backends=[],
        pagination_class=None,
    )
    def price_range(self, request, id=None):
        category = self.get_object()

        serializer = CategoryPriceRangeSerializer(
            get_category_price_range(category),
        )

        return Response(serializer.data)

    @extend_schema(
        request=FeaturedIconUploadSerializer,
        responses={
            200: FeaturedCategorySerializer,
        },
        description=(
            "Upload or replace the featured icon for a category. "
            "The category does not need to be featured yet."
        ),
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="featured-icon",
        parser_classes=[MultiPartParser, FormParser],
    )
    def featured_icon(self, request, *args, **kwargs):
        category = self.get_object()

        serializer = FeaturedIconUploadSerializer(
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)

        category = upload_featured_category_icon(
            category=category,
            featured_icon=serializer.validated_data["featured_icon"],
            user=request.user,
        )

        return Response(
            FeaturedCategorySerializer(
                category,
                context=self.get_serializer_context(),
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=None,
        responses={
            200: FeaturedCategorySerializer,
        },
        description=(
            "Mark a category as featured. "
            "The category must have a valid featured icon."
        ),
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="feature",
    )
    def mark_as_featured(self, request, *args, **kwargs):
        category = self.get_object()

        category = mark_category_as_featured(
            category=category,
            user=request.user,
        )

        return Response(
            FeaturedCategorySerializer(
                category,
                context=self.get_serializer_context(),
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=None,
        responses={
            200: FeaturedCategorySerializer,
        },
        description=(
            "Remove a category from featured categories. "
            "The existing featured icon will be preserved."
        ),
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="unfeature",
    )
    def remove_from_featured(self, request, *args, **kwargs):
        category = self.get_object()

        category = remove_category_from_featured(
            category=category,
            user=request.user,
        )

        return Response(
            FeaturedCategorySerializer(
                category,
                context=self.get_serializer_context(),
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=None,
        responses={
            200: FeaturedCategorySerializer(many=True),
        },
        description="Retrieve the publicly visible featured categories.",
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="featured",
        pagination_class=None,
        filter_backends=[],
    )
    def featured(self, request, *args, **kwargs):
        queryset = (
            self.get_queryset()
            .filter(
                is_featured=True,
                is_active=True,
                deleted_at__isnull=True,
            )
            .order_by(
                "featured_display_order",
                "id",
            )
        )

        serializer = FeaturedCategorySerializer(
            queryset,
            many=True,
            context=self.get_serializer_context(),
        )

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=FeaturedCategoryReorderSerializer,
        responses={
            200: FeaturedCategorySerializer(many=True),
        },
        description=(
            "Reorder all currently featured categories. "
            "The request must include every active featured "
            "category exactly once."
        ),
    )
    @action(
        detail=False,
        methods=["patch"],
        url_path="featured/reorder",
    )
    def reorder_featured(self, request, *args, **kwargs):
        serializer = FeaturedCategoryReorderSerializer(
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)

        categories = reorder_featured_categories(
            category_ids=serializer.validated_data["category_ids"],
            user=request.user,
        )

        return Response(
            FeaturedCategorySerializer(
                categories,
                many=True,
                context=self.get_serializer_context(),
            ).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=None,
        responses={
            200: FeaturedCategorySerializer,
        },
        description=(
            "Remove a category's featured icon. "
            "The category must not currently be featured."
        ),
    )
    # Same route as `featured_icon` (a router keeps one handler per route,
    # so a second `@action` on this url_path left DELETE unrouted, 405).
    # `self.action` is still `remove_featured_icon` for DELETE, which is
    # the key `custom_permissions` uses.
    @featured_icon.mapping.delete
    def remove_featured_icon(self, request, *args, **kwargs):
        category = self.get_object()

        category = remove_featured_category_icon(
            category=category,
            user=request.user,
        )

        return Response(
            FeaturedCategorySerializer(
                category,
                context=self.get_serializer_context(),
            ).data,
            status=status.HTTP_200_OK,
        )
