# product_api/views/v1/brand.py
from django.db.models import Count, Exists, OuterRef, Q
from rest_framework import viewsets
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.parsers import JSONParser, MultiPartParser, FormParser
from django_filters.rest_framework import DjangoFilterBackend
from django.shortcuts import get_object_or_404
from rest_framework.decorators import action
from rest_framework.response import Response
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiTypes,
    extend_schema,
    extend_schema_view,
)

from EcommerceBackend.core.permission import (
    ModelPermissionAccess,
    PublicReadPermissionMixin,
)

from category_api.services import get_category_descendant_ids
from product_api.filters import BrandFilter
from product_api.models import Brand, Product
from category_api.models import Category
from product_api.serializers import (
    BrandListSerializer,
    BrandDetailSerializer,
    BrandCreateUpdateSerializer,
    BrandSummarySerializer,
    BrandCategorySerializer,
    BrandPriceRangeSerializer,
    BrandReorderSerializer,
    BrandReorderResultSerializer,
    BrandSummaryCountsSerializer,
)
from product_api.services import (
    BrandService,
    get_brand_categories,
    get_brand_price_range,
)


BRAND_LOOKUP_PARAMETER = OpenApiParameter(
    name="id",
    type=OpenApiTypes.STR,
    location=OpenApiParameter.PATH,
    description="Brand ID or slug",
)


@extend_schema(tags=["Brands"])
@extend_schema_view(
    retrieve=extend_schema(
        parameters=[BRAND_LOOKUP_PARAMETER],
    )
)
class BrandViewSet(PublicReadPermissionMixin, viewsets.ModelViewSet):
    public_actions = PublicReadPermissionMixin.public_actions + [
        "category_brands",
        "price_range",
        "categories",
    ]
    parser_classes = [
        MultiPartParser,
        FormParser,
    ]
    filter_backends = [
        DjangoFilterBackend,
        SearchFilter,
        OrderingFilter,
    ]
    filterset_class = BrandFilter
    search_fields = [
        'name',
        'description',
    ]
    ordering_fields = [
        "display_order",
        "name",
        "product_count",
        "created_at",
        "id",
    ]
    ordering = ["display_order", "id"]
    # Reads in `public_actions` stay open; every other action needs the
    # Django model permission (add/change/delete_brand), and `reorder`
    # needs change_brand instead of the POST default (add_brand).
    permission_classes = [ModelPermissionAccess]
    custom_permissions = {
        "reorder": "change_brand",
        "activate": "change_brand",
        "deactivate": "change_brand",
        "summary": "view_brand",
    }
    lookup_field = "id"
    lookup_url_kwarg = "id"
    lookup_value_regex = r"[^/]+"

    def perform_destroy(self, instance):
        BrandService.delete_brand(instance=instance, user=self.request.user)

    def get_queryset(self):
        queryset = Brand.objects.filter(deleted_at__isnull=True)

        if not self._includes_inactive():
            queryset = queryset.filter(is_active=True)

        if self.action == 'list' or self._orders_by_product_count():
            # Total active products per brand (issue #911), the same
            # unscoped-count precedent as AttributeValueViewSet's
            # product_count annotation: not filtered by whatever the
            # admin product list currently has applied.
            queryset = queryset.annotate(
                product_count=Count(
                    'products',
                    filter=Q(products__is_active=True),
                ),
            )

        return queryset

    def _orders_by_product_count(self):
        """True when `ordering` names `product_count` (issue #986).

        `product_count` is an annotation, so any action that applies the
        ordering filter needs it, not only the list.
        """
        request = getattr(self, 'request', None)
        if request is None:
            return False
        ordering = request.query_params.get('ordering') or ''
        return 'product_count' in ordering

    def _includes_inactive(self):
        """Whether this request may reach inactive brands (issue #979).

        Writes and activate/deactivate are permission-gated already and
        must find an inactive brand. Reads see one only on request
        (`include_inactive=true`) and only with `view_brand`; everything
        else, the storefront included, sees active brands only.
        """
        if self.action in (
            'update', 'partial_update', 'destroy', 'activate', 'deactivate',
        ):
            return True

        request = getattr(self, 'request', None)
        if self.action not in ('list', 'retrieve') or request is None:
            return False

        flag = request.query_params.get('include_inactive', '')
        return (
            flag.lower() in ('1', 'true')
            and request.user.is_authenticated
            and request.user.has_perm('product_api.view_brand')
        )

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

    def get_serializer_class(self):
        if self.action == 'list':
            return BrandListSerializer
        elif self.action == 'retrieve':
            return BrandDetailSerializer
        else:
            return BrandCreateUpdateSerializer

    @extend_schema(
        summary="List brands by category",
        description=(
            "Return unique active brands associated with products "
            "belonging to the selected category or any of its descendants. "
            "The category can be identified by ID or slug."
        ),
        parameters=[
            OpenApiParameter(
                name="category_id",
                type=str,
                location=OpenApiParameter.PATH,
                required=True,
                description="Category ID or slug.",
            ),
        ],
        responses={
            200: BrandSummarySerializer(many=True),
        },
        filters=False,
    )
    @action(
        detail=False,
        methods=["get"],
        url_path=r"category/(?P<category_id>[^/.]+)",
        url_name="category-brands",
    )
    def category_brands(self, request, category_id=None):
        category_queryset = Category.objects.filter(
            deleted_at__isnull=True,
        )

        if category_id.isdigit():
            category = get_object_or_404(
                category_queryset,
                id=int(category_id),
            )
        else:
            category = get_object_or_404(
                category_queryset,
                slug=category_id,
            )

        category_ids = get_category_descendant_ids(category)

        queryset = self.get_queryset().filter(
            products__categories__id__in=category_ids,
        ).distinct()

        page = self.paginate_queryset(queryset)

        if page is not None:
            serializer = BrandSummarySerializer(
                page,
                many=True,
                context={"request": request},
            )
            return self.get_paginated_response(serializer.data)

        serializer = BrandSummarySerializer(
            queryset,
            many=True,
            context={"request": request},
        )

        return Response(serializer.data)

    @extend_schema(
        tags=["Brands"],
        summary="Brand price range",
        parameters=[BRAND_LOOKUP_PARAMETER],
        responses={200: BrandPriceRangeSerializer},
        filters=False,
        description=(
            "Return the minimum and maximum effective selling price "
            "(product discount and sales campaigns applied) of the "
            "brand's active products. Upcoming products are excluded. "
            "Both prices are null when the brand has no eligible product."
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
        brand = self.get_object()

        serializer = BrandPriceRangeSerializer(get_brand_price_range(brand))

        return Response(serializer.data)

    @extend_schema(
        tags=["Brands"],
        summary="Categories of a brand",
        parameters=[BRAND_LOOKUP_PARAMETER],
        responses={200: BrandCategorySerializer(many=True)},
        filters=False,
        description=(
            "Return the active categories that hold at least one active "
            "product of the brand, plus their ancestors, so each one "
            "can be used as the product list's descendant-inclusive "
            "`categories` filter with a non-empty result. A plain, "
            "unpaginated list ordered like the category list."
        ),
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="categories",
        filter_backends=[],
        pagination_class=None,
    )
    def categories(self, request, id=None):
        brand = self.get_object()

        serializer = BrandCategorySerializer(
            get_brand_categories(brand), many=True,
        )

        return Response(serializer.data)

    @extend_schema(
        summary="Reorder brands",
        description=(
            "Save a new brand order in one transaction. Send the brand "
            "ids in their new order; a subset (e.g. one admin page) is "
            "allowed, and those brands keep the positions they hold. "
            "Active brands are renumbered 1..N. Requires "
            "`product_api.change_brand`."
        ),
        request=BrandReorderSerializer,
        responses={200: BrandReorderResultSerializer(many=True)},
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="reorder",
        parser_classes=[JSONParser],
        filter_backends=[],
        pagination_class=None,
    )
    def reorder(self, request):
        serializer = BrandReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        brands = BrandService.reorder_brands(
            brand_ids=serializer.validated_data["brand_ids"],
            user=request.user,
        )

        return Response(
            BrandReorderResultSerializer(brands, many=True).data
        )

    @extend_schema(
        summary="Deactivate a brand",
        description=(
            "Hide the brand from the storefront and from every reader "
            "that lists active brands. The other active brands are "
            "renumbered 1..N. Requires `product_api.change_brand`."
        ),
        request=None,
        responses={200: BrandDetailSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="deactivate",
        filter_backends=[],
        pagination_class=None,
    )
    def deactivate(self, request, id=None):
        brand = BrandService.set_active(
            instance=self.get_object(), is_active=False, user=request.user,
        )
        return Response(BrandDetailSerializer(
            brand, context={"request": request},
        ).data)

    @extend_schema(
        summary="Activate a brand",
        description=(
            "Show the brand again. It is placed last in the order. "
            "Requires `product_api.change_brand`."
        ),
        request=None,
        responses={200: BrandDetailSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="activate",
        filter_backends=[],
        pagination_class=None,
    )
    def activate(self, request, id=None):
        brand = BrandService.set_active(
            instance=self.get_object(), is_active=True, user=request.user,
        )
        return Response(BrandDetailSerializer(
            brand, context={"request": request},
        ).data)

    @extend_schema(
        summary="Brand summary counts",
        description=(
            "Total, active and inactive brands, and how many have at "
            "least one active product (`with_products`) or none "
            "(`without_products`), for the admin brands page and the "
            "dashboard. Requires `product_api.view_brand`."
        ),
        responses={200: BrandSummaryCountsSerializer},
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="summary",
        filter_backends=[],
        pagination_class=None,
    )
    def summary(self, request):
        # `has_product` is the same Exists as `BrandFilter.no_product`
        # and the list's `product_count`: active, non-deleted products.
        counts = Brand.objects.filter(
            deleted_at__isnull=True,
        ).annotate(
            has_product=Exists(
                Product.objects.filter(
                    brand=OuterRef('pk'),
                    is_active=True,
                    deleted_at__isnull=True,
                )
            ),
        ).aggregate(
            total=Count('id'),
            active=Count('id', filter=Q(is_active=True)),
            inactive=Count('id', filter=Q(is_active=False)),
            with_products=Count('id', filter=Q(has_product=True)),
            without_products=Count('id', filter=Q(has_product=False)),
        )
        return Response(counts)
