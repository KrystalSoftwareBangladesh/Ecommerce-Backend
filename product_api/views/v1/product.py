# product_api/views/v1/product.py
from django.db.models import (
    Sum, Value, IntegerField, Q, Avg, Count, F, Case, When,
)
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import (
    extend_schema, extend_schema_view, OpenApiParameter,
    OpenApiTypes,
)

from rest_framework import viewsets, filters, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from django_filters.rest_framework import DjangoFilterBackend
import django_filters

from EcommerceBackend.core.permission import (
    CustomPermissionAccessMixin,
    ModelPermissionAccess,
    PublicReadPermissionMixin,
)
from EcommerceBackend.core.choices import ModerationStatus
from category_api.models import Category
from category_api.services import get_category_descendant_ids
from product_api.models import (
    Product, ProductVariant, ProductImage, ProductPriceHistory,
)
from review_api.models import Review
from product_api.services import (
    increment_product_view_count,
    soft_delete_product,
    get_top_selling_products,
    get_restock_insight,
    get_product_overview,
    bulk_update_product_brand,
    bulk_update_product_warranty,
    product_has_category,
    product_has_image,
    get_product_categories,
    get_storefront_product_queryset,
    get_attribute_facets,
    parse_attribute_selections,
)
from product_api.filters import ProductAttributeFilterBackend
from product_api.services.pricing import (
    effective_price_expression, filter_campaign_products, filter_on_sale,
)
from product_api.services.product_discount import (
    BulkDiscountBlocked,
    bulk_remove_product_discount,
    bulk_set_product_discount,
    remove_product_discount,
    set_product_discount,
)
from product_api.serializers.product_discount import (
    ProductBulkDiscountRemoveResultSerializer,
    ProductBulkDiscountResultSerializer,
    ProductBulkDiscountSerializer,
    ProductDiscountSerializer,
    ProductIdsSerializer,
)
from product_api.utils.price_visibility import can_see_upcoming_prices
from product_api.serializers import (
    ProductListSerializer,
    ProductDetailSerializer,
    ProductCreateSerializer,
    ProductUpdateSerializer,
    ProductVariantListSerializer,
    ProductPriceHistoryListSerializer,
    ProductVariantDetailSerializer,
    ProductVariantCreateUpdateSerializer,
    ProductImageListSerializer,
    TopSellingProductsReportSerializer,
    TopSellingProductsQuerySerializer,
    RestockInsightReportSerializer,
    ProductOverviewSerializer,
    ProductBulkBrandUpdateSerializer,
    ProductBulkBrandUpdateResultSerializer,
    ProductBulkWarrantyUpdateSerializer,
    ProductBulkWarrantyUpdateResultSerializer,
    RestockInsightQuerySerializer,
    ProductCategoriesQuerySerializer,
    ProductCategoriesReportSerializer,
    AttributeFacetSerializer,
)
from review_api.serializers import (
    ReviewListSerializer,
    ProductReviewSummarySerializer,
    ReviewEligibilitySerializer,
)
from review_api.services.review import get_review_eligibility
from product_question_api.serializers import (
    ProductQuestionAskSerializer,
    ProductQuestionPublicSerializer,
)
from product_question_api.services.product_question import (
    ask_question,
    get_storefront_questions,
)
from product_question_api.throttles import (
    ProductQuestionGuestThrottle,
    ProductQuestionUserThrottle,
)


PRODUCT_LOOKUP_PARAMETER = OpenApiParameter(
    name="id",
    type=OpenApiTypes.STR,
    location=OpenApiParameter.PATH,
    description="Product ID or slug",
)


class ProductFilter(django_filters.FilterSet):
    categories = django_filters.BaseInFilter(
        field_name='categories__id',
        lookup_expr='in',
        method='filter_categories',
    )
    brands = django_filters.BaseInFilter(
        field_name='brand__id',
        lookup_expr='in',
        method='filter_brands',
    )
    is_zero = django_filters.BooleanFilter(
        method='filter_is_zero',
    )
    has_image = django_filters.BooleanFilter(
        method='filter_has_image',
    )
    has_category = django_filters.BooleanFilter(
        method='filter_has_category',
    )
    has_warranty = django_filters.BooleanFilter(
        method='filter_has_warranty',
    )
    on_sale = django_filters.BooleanFilter(
        method='filter_on_sale',
    )
    campaign = django_filters.CharFilter(
        method='filter_campaign',
    )
    min_price = django_filters.NumberFilter(
        method='filter_min_price', min_value=0,
    )
    max_price = django_filters.NumberFilter(
        method='filter_max_price', min_value=0,
    )

    class Meta:
        model = Product
        fields = [
            'categories', 'brands', 'is_zero', 'is_out_of_stock',
            'is_upcoming', 'has_image', 'has_category',
            'has_warranty', 'on_sale', 'campaign',
            'min_price', 'max_price',
        ]

    def _filter_price(self, queryset, lookup, value):
        if value is None:
            return queryset
        # An upcoming product's price is hidden from this user, so a
        # price bound must not probe it (issue #971, like #871 and #817):
        # an active price filter leaves upcoming products out.
        if not can_see_upcoming_prices(self.request.user):
            queryset = queryset.filter(is_upcoming=False)
        return queryset.alias(
            _price_filter_key=effective_price_expression(),
        ).filter(**{f'_price_filter_key__{lookup}': value})

    def filter_min_price(self, queryset, name, value):
        """``min_price`` keeps products whose effective price is >= it."""
        return self._filter_price(queryset, 'gte', value)

    def filter_max_price(self, queryset, name, value):
        """``max_price`` keeps products whose effective price is <= it."""
        return self._filter_price(queryset, 'lte', value)

    def filter_campaign(self, queryset, name, value):
        """
        ``campaign=<slug>`` lists the products of a campaign that is live
        now (upcoming and out-of-stock ones are never discounted, so they
        are left out). An unknown, scheduled or finished campaign lists
        nothing, never the whole catalogue.
        """
        if not value:
            return queryset
        return filter_campaign_products(queryset, value)

    def filter_on_sale(self, queryset, name, value):
        """``on_sale=true`` lists products with a discount applying now."""
        if value is None:
            return queryset
        return filter_on_sale(queryset, value)

    def filter_categories(self, queryset, name, value):
        """
        A category's products are its own plus every descendant
        category's (issue #905): data migrated from the old WordPress
        store tagged a product with its whole category chain, so this
        mirrors that by expanding the requested id(s) instead, matching
        the descendant-inclusive pattern already used by
        ``get_category_price_range`` and the brand-by-category lookup.

        Expanding via a to-table subquery, not a ``categories__id__in``
        join, keeps this filter from fanning out the queryset's own
        ``reviews``-based ``average_rating``/``total_reviews``
        annotations the way an extra many-to-many join would.
        """
        if not value:
            return queryset

        category_ids = set()
        for category in Category.objects.filter(
            id__in=value, deleted_at__isnull=True,
        ):
            category_ids |= get_category_descendant_ids(category)

        product_ids = Product.categories.through.objects.filter(
            category_id__in=category_ids,
        ).values('product_id')

        return queryset.filter(pk__in=product_ids)

    def filter_brands(self, queryset, name, value):
        """
        ``brands`` accepts real brand ids plus the sentinel ``0`` for
        "no brand assigned" (issue #911): ``Product.brand`` is a
        nullable FK, so a sentinel distinct from any real id is
        needed to make unassigned products selectable from the same
        multi-select filter as real brand ids, e.g.
        ``?brands=0,3,7``.
        """
        if not value:
            return queryset

        sentinel = '0'
        brand_ids = [v for v in value if v != sentinel]

        condition = Q(pk__in=[])
        if brand_ids:
            condition |= Q(brand_id__in=brand_ids)
        if sentinel in value:
            condition |= Q(brand__isnull=True)

        return queryset.filter(condition)

    def filter_has_image(self, queryset, name, value):
        """``has_image=false`` lists products with no active image (#916)."""
        if value is None:
            return queryset
        return queryset.filter(
            product_has_image() if value else ~product_has_image())

    def filter_has_category(self, queryset, name, value):
        """``has_category=false`` lists products with no category (#916)."""
        if value is None:
            return queryset
        return queryset.filter(
            product_has_category() if value else ~product_has_category())

    def filter_has_warranty(self, queryset, name, value):
        """``has_warranty=false`` lists products with no warranty text."""
        if value is None:
            return queryset
        return queryset.filter(warranty="") if not value \
            else queryset.exclude(warranty="")

    def filter_is_zero(self, queryset, name, value):
        if value is None:
            return queryset

        zero_price = Q(current_selling_price=0)

        # An upcoming product's price is hidden from this user, so it
        # must not be probed through this filter either (issue #871):
        # the filter only ever matches non-upcoming products.
        if not can_see_upcoming_prices(self.request.user):
            zero_price &= Q(is_upcoming=False)

        if value:
            return queryset.filter(zero_price)

        return queryset.exclude(zero_price)


class ProductOrderingFilter(filters.BaseFilterBackend):
    # Price sorts are handled separately (see `_order_by_price`): they
    # must not reveal the hidden price of an upcoming product.
    price_ordering = {
        "price_low": False,
        "price_high": True,
    }
    ordering_map = {
        "popularity": ["-view_count", "id"],
        "rating": ["-average_rating", "-total_reviews", "id"],
        "latest": ["-created_at", "id"],
        "name_asc": ["name", "id"],
        "name_desc": ["-name", "id"],
    }
    default_ordering = ["-view_count", "id"]

    def _order_by_price(self, request, queryset, descending):
        if can_see_upcoming_prices(request.user):
            prefix = "-" if descending else ""
            return queryset.annotate(
                price_sort_key=effective_price_expression(),
            ).order_by(f"{prefix}price_sort_key", "id")

        # An upcoming product's price is hidden from this user, so it
        # must not decide where the product lands either (issue #817):
        # it gets no sort key, goes last in both directions, and its
        # rows are then ordered by id alone.
        price_field = Product._meta.get_field("current_selling_price")
        sort_key = F("visible_price_sort_key")
        return queryset.annotate(
            visible_price_sort_key=Case(
                When(is_upcoming=True, then=Value(None)),
                default=effective_price_expression(),
                output_field=price_field,
            ),
        ).order_by(
            sort_key.desc(nulls_last=True) if descending
            else sort_key.asc(nulls_last=True),
            "id",
        )

    def filter_queryset(self, request, queryset, view):
        ordering = request.query_params.get("ordering")

        if not ordering:
            return queryset.order_by(*self.default_ordering)

        if ordering in self.price_ordering:
            return self._order_by_price(
                request, queryset, self.price_ordering[ordering],
            )

        ordering_fields = self.ordering_map.get(ordering)

        if ordering_fields:
            return queryset.order_by(*ordering_fields)

        return queryset.order_by(*self.default_ordering)


@extend_schema(tags=["Products"])
@extend_schema_view(
    retrieve=extend_schema(
        parameters=[
            OpenApiParameter(
                name="id",
                type=OpenApiTypes.STR,
                location=OpenApiParameter.PATH,
                description="Product ID or slug",
            )
        ]
    )
)
class ProductViewSet(
    CustomPermissionAccessMixin,
    PublicReadPermissionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated]
    public_actions = PublicReadPermissionMixin.public_actions + [
        "product_variants", "product_images", "product_reviews",
        "product_review_summary", "categories", "attribute_facets",
        "product_questions", "ask_product_question",
    ]
    custom_permissions = {
        "create": "add_product",
        "update": "change_product",
        "partial_update": "change_product",
        "destroy": "delete_product",
        "restock_insight": "view_product",
        "overview": "view_product",
        "price_history": "view_product",
        "bulk_update_brand": "change_product",
        "bulk_update_warranty": "change_product",
        "discount": "set_product_discount",
        "remove_discount": "set_product_discount",
        "bulk_set_discount": "set_product_discount",
        "bulk_remove_discount": "set_product_discount",
    }
    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        ProductAttributeFilterBackend,
        ProductOrderingFilter,
    ]
    filterset_class = ProductFilter
    search_fields = ['name']
    lookup_field = "id"
    lookup_url_kwarg = "id"
    lookup_value_regex = r"[^/]+"

    def get_object(self):
        lookup_value = self.kwargs[self.lookup_url_kwarg or self.lookup_field]

        queryset = self.filter_queryset(self.get_queryset())

        if lookup_value.isdigit():
            obj = get_object_or_404(queryset, pk=int(lookup_value))
        else:
            obj = get_object_or_404(queryset, slug=lookup_value)

        self.check_object_permissions(self.request, obj)
        return obj

    def get_queryset(self):
        return get_storefront_product_queryset(user=self.request.user)

    def get_serializer_class(self):
        if self.action == 'list':
            return ProductListSerializer
        if self.action == 'retrieve':
            return ProductDetailSerializer
        if self.action == 'create':
            return ProductCreateSerializer
        if self.action in ['update', 'partial_update']:
            return ProductUpdateSerializer
        return ProductDetailSerializer

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()

        increment_product_view_count(product=instance)

        serializer = self.get_serializer(instance)

        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        product = self.get_object()
        soft_delete_product(product, deleted_by=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        summary="Product variants",
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        responses=ProductVariantListSerializer(many=True),
    )
    @action(detail=True, methods=['get'], url_path='product-variants')
    def product_variants(self, request, id=None):
        product = self.get_object()
        queryset = ProductVariant.objects.filter(
            product=product,
            is_active=True,
        ).select_related('product').annotate(
            current_stock=Coalesce(
                Sum('movements__quantity'),
                Value(0),
                output_field=IntegerField()
            )
        ).order_by('sku', 'id')

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = ProductVariantListSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = ProductVariantListSerializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(
        summary="Product images",
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        responses=ProductImageListSerializer(many=True),
    )
    @action(detail=True, methods=['get'], url_path='product-images')
    def product_images(self, request, id=None):
        product = self.get_object()
        queryset = ProductImage.objects.select_related('product').filter(
            product=product,
            is_active=True,
            deleted_at__isnull=True,
        ).order_by('display_order', 'created_at', 'id')

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = ProductImageListSerializer(
                page,
                many=True,
                context=self.get_serializer_context(),
            )
            return self.get_paginated_response(serializer.data)

        serializer = ProductImageListSerializer(
            queryset,
            many=True,
            context=self.get_serializer_context(),
        )
        return Response(serializer.data)

    @extend_schema(
        tags=["Products"],
        summary="Product price history (staff)",
        description=(
            "Every price change of one product, newest first. Needs "
            "`product_api.view_product`."
        ),
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        responses=ProductPriceHistoryListSerializer(many=True),
    )
    @action(detail=True, methods=['get'], url_path='price-history')
    def price_history(self, request, id=None):
        product = self.get_object()
        queryset = ProductPriceHistory.objects.filter(
            product=product,
        ).select_related('changed_by').order_by('-changed_at', '-id')

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = ProductPriceHistoryListSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = ProductPriceHistoryListSerializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(
        summary="Product reviews",
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        responses=ReviewListSerializer(many=True),
    )
    @action(detail=True, methods=['get'], url_path='reviews')
    def product_reviews(self, request, id=None):
        product = self.get_object()
        queryset = Review.objects.filter(
            product=product,
            is_active=True,
        )

        if request.user.is_authenticated:
            queryset = queryset.filter(
                Q(status=ModerationStatus.APPROVED)
                | Q(
                    status=ModerationStatus.PENDING,
                    created_by=request.user,
                )
            )
        else:
            queryset = queryset.filter(
                status=ModerationStatus.APPROVED,
            )

        status_value = request.query_params.get("status")
        if status_value:
            queryset = queryset.filter(status=status_value)

        search = request.query_params.get("search")
        if search:
            queryset = queryset.filter(
                Q(title__icontains=search)
                | Q(body__icontains=search)
            )

        queryset = queryset.select_related(
            "created_by"
        ).order_by(
            "-created_at",
            "id",
        )

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = ReviewListSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = ReviewListSerializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(
        summary="Product review summary",
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        responses=ProductReviewSummarySerializer,
    )
    @action(detail=True, methods=["get"], url_path="review-summary")
    def product_review_summary(self, request, id=None):
        product = self.get_object()

        summary = (
            Review.objects.filter(
                product=product,
                is_active=True,
                status=ModerationStatus.APPROVED,
            )
            .aggregate(
                average_rating=Avg("rating"),
                total_reviews=Count("id"),
            )
        )

        serializer = ProductReviewSummarySerializer(summary)
        return Response(serializer.data)

    @extend_schema(
        summary="Can the current user review this product",
        description=(
            "Only a user with an active order of the product (any "
            "channel, not cancelled or returned) and no existing "
            "review of it may review it. `reason` is `NOT_PURCHASED` "
            "or `ALREADY_REVIEWED` when `can_review` is false."
        ),
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        responses=ReviewEligibilitySerializer,
    )
    @action(detail=True, methods=["get"], url_path="review-eligibility")
    def product_review_eligibility(self, request, id=None):
        product = self.get_object()

        eligibility = get_review_eligibility(
            user=request.user,
            product=product,
        )

        serializer = ReviewEligibilitySerializer(eligibility)
        return Response(serializer.data)

    @extend_schema(
        summary="Product questions",
        description=(
            "Answered questions of the product. A signed-in user also "
            "gets their own questions still waiting for an answer "
            "(`status` `PENDING`)."
        ),
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        responses=ProductQuestionPublicSerializer(many=True),
    )
    @action(detail=True, methods=["get"], url_path="questions")
    def product_questions(self, request, id=None):
        product = self.get_object()
        queryset = get_storefront_questions(
            product=product,
            user=request.user,
        )

        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = ProductQuestionPublicSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = ProductQuestionPublicSerializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(
        summary="Ask a question about the product",
        description=(
            "Open to guests. A guest sends `name` and an `email` or a "
            "`phone` (at least one); the question is linked to the "
            "account with that email or phone, or to a new password-less "
            "customer account. A signed-in user asks as themselves. The "
            "question is public only after staff answer it. Throttled: "
            "5/hour per guest, 20/hour per user."
        ),
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        request=ProductQuestionAskSerializer,
        responses={201: ProductQuestionPublicSerializer},
    )
    @product_questions.mapping.post
    def ask_product_question(self, request, id=None):
        product = self.get_object()
        serializer = ProductQuestionAskSerializer(
            data=request.data,
            context=self.get_serializer_context(),
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        product_question = ask_question(
            product=product,
            question=data["question"],
            user=request.user,
            name=data.get("name", ""),
            email=data.get("email", ""),
            phone=data.get("phone", ""),
        )
        return Response(
            ProductQuestionPublicSerializer(product_question).data,
            status=status.HTTP_201_CREATED,
        )

    def get_throttles(self):
        if self.action == "ask_product_question":
            return [
                ProductQuestionGuestThrottle(),
                ProductQuestionUserThrottle(),
            ]
        return super().get_throttles()

    @extend_schema(
        summary="Top selling products",
        description=(
            "Returns the five best-selling products for a reporting "
            "period ending today. CANCELLED and RETURNED sales "
            "are excluded. Sold units are aggregated across all "
            "variants of each product."
        ),
        parameters=[
            OpenApiParameter(
                name="days",
                type=int,
                required=False,
                description=(
                    "Reporting period length in days. "
                    "Default 90, maximum 365."
                ),
            ),
        ],
        request=None,
        responses={200: TopSellingProductsReportSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='top-selling',
        filter_backends=[],
        pagination_class=None,
    )
    def top_selling(self, request):
        query_serializer = TopSellingProductsQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)

        data = get_top_selling_products(
            days=query_serializer.validated_data['days'],
            request=request,
        )

        serializer = TopSellingProductsReportSerializer({
            'success': True,
            'data': data,
        })
        return Response(serializer.data)

    @extend_schema(
        summary="Restock insight",
        description=(
            "Products with high recent sales velocity against low "
            "current stock-on-hand -- a plain rule-based threshold "
            "(sold units per day vs. stock on hand), not a prediction "
            "or machine-learning recommendation. Flags a product when "
            "its estimated days of stock remaining, at its own recent "
            "sales rate, is below `cover_days`. CANCELLED and RETURNED "
            "sales are excluded; products with no sales in the window "
            "are never flagged. Returns at most 10 products, most "
            "urgent (lowest days of cover) first."
        ),
        parameters=[
            OpenApiParameter(
                name="days",
                type=int,
                required=False,
                description=(
                    "Reporting period length in days, used to compute "
                    "sales velocity. Default 90, maximum 365."
                ),
            ),
            OpenApiParameter(
                name="cover_days",
                type=int,
                required=False,
                description=(
                    "Days-of-cover threshold below which a product is "
                    "flagged. Default 7, maximum 90."
                ),
            ),
        ],
        request=None,
        responses={200: RestockInsightReportSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='reports/restock-insight',
        filter_backends=[],
        pagination_class=None,
    )
    def restock_insight(self, request):
        query_serializer = RestockInsightQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)

        data = get_restock_insight(
            days=query_serializer.validated_data['days'],
            cover_days=query_serializer.validated_data['cover_days'],
        )

        serializer = RestockInsightReportSerializer({
            'success': True,
            'data': data,
        })
        return Response(serializer.data)

    @extend_schema(
        summary="Products overview",
        description=(
            "Catalog figures for the admin products page and dashboard, "
            "over every active product and with no stock figure: total, "
            "new in 30 days, available (not manually out of stock, not "
            "upcoming), out of stock (the manual flag), upcoming, zero "
            "price (upcoming excluded) and products needing attention "
            "(no active image, category or brand, with each count). "
            "`pending_reviews`, `unanswered_questions` and "
            "`best_seller_30d` are `null` unless the caller also holds "
            "`review_api.view_review`, "
            "`product_question_api.view_productquestion` or "
            "`sale_api.view_sale`. Requires `product_api.view_product`."
        ),
        request=None,
        responses={200: ProductOverviewSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='reports/overview',
        filter_backends=[],
        pagination_class=None,
    )
    def overview(self, request):
        user = request.user
        data = get_product_overview(
            include_reviews=user.has_perm('review_api.view_review'),
            include_questions=user.has_perm(
                'product_question_api.view_productquestion'),
            include_best_seller=user.has_perm('sale_api.view_sale'),
        )
        return Response(ProductOverviewSerializer(data).data)

    @extend_schema(
        summary="Bulk update product brand",
        description=(
            "Sets the brand of 1-100 products at once, or clears it when "
            "`brand` is null. All-or-nothing: an unknown or deleted "
            "product, an unknown or inactive brand, or more than 100 ids "
            "returns 400 and changes nothing. Products that already have "
            "the target brand are listed under `unchanged` and are not "
            "rewritten. With `dry_run` nothing is changed and the same "
            "report is returned, for a confirmation step. Requires "
            "`product_api.change_product`."
        ),
        request=ProductBulkBrandUpdateSerializer,
        responses={200: ProductBulkBrandUpdateResultSerializer},
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='bulk-update-brand',
        filter_backends=[],
        pagination_class=None,
    )
    def bulk_update_brand(self, request):
        serializer = ProductBulkBrandUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        result = bulk_update_product_brand(
            product_ids=data['product_ids'],
            brand=data['brand'],
            updated_by=request.user,
            dry_run=data['dry_run'],
        )
        return Response(ProductBulkBrandUpdateResultSerializer(result).data)

    @extend_schema(
        summary="Bulk update product warranty",
        description=(
            "Sets the warranty text of 1-100 products at once, or clears "
            "it when `warranty` is an empty string. All-or-nothing: an "
            "unknown or deleted product, a warranty over 100 characters, "
            "or more than 100 ids returns 400 and changes nothing. "
            "Products that already have the target value are listed under "
            "`unchanged` and are not rewritten. With `dry_run` nothing is "
            "changed and the same report is returned, for a confirmation "
            "step. Requires `product_api.change_product`."
        ),
        request=ProductBulkWarrantyUpdateSerializer,
        responses={200: ProductBulkWarrantyUpdateResultSerializer},
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='bulk-update-warranty',
        filter_backends=[],
        pagination_class=None,
    )
    def bulk_update_warranty(self, request):
        serializer = ProductBulkWarrantyUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        result = bulk_update_product_warranty(
            product_ids=data['product_ids'],
            warranty=data['warranty'],
            updated_by=request.user,
            dry_run=data['dry_run'],
        )
        return Response(
            ProductBulkWarrantyUpdateResultSerializer(result).data)

    @extend_schema(
        summary="Set a product discount",
        description=(
            "Sets or replaces the discount of one product: `discount_type` "
            "FLAT or PERCENTAGE and `discount_value`, permanent (no dates) "
            "or scheduled (`starts_at` and `ends_at` together). Refused "
            "(400) for an upcoming or out-of-stock product, a percentage "
            "of 100 or more, or a flat amount not below the price. "
            "Returns the product. Requires "
            "`product_api.set_product_discount`."
        ),
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        request=ProductDiscountSerializer,
        responses={200: ProductDetailSerializer},
    )
    @action(
        detail=True,
        methods=['put'],
        url_path='discount',
        filter_backends=[],
        pagination_class=None,
    )
    def discount(self, request, id=None):
        product = self.get_object()
        serializer = ProductDiscountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        product = set_product_discount(
            product=product,
            discount_type=data['discount_type'],
            discount_value=data['discount_value'],
            starts_at=data['starts_at'],
            ends_at=data['ends_at'],
            user=request.user,
        )
        return Response(ProductDetailSerializer(
            product, context=self.get_serializer_context(),
        ).data)

    @extend_schema(
        summary="Remove a product discount",
        description=(
            "Clears the product's discount; a product without one is "
            "returned unchanged. Requires `product_api.set_product_"
            "discount`."
        ),
        parameters=[PRODUCT_LOOKUP_PARAMETER],
        request=None,
        responses={200: ProductDetailSerializer},
    )
    @discount.mapping.delete
    def remove_discount(self, request, id=None):
        product = remove_product_discount(
            product=self.get_object(), user=request.user,
        )
        return Response(ProductDetailSerializer(
            product, context=self.get_serializer_context(),
        ).data)

    @extend_schema(
        summary="Bulk set product discounts",
        description=(
            "Gives 1-100 products the same discount, all or nothing. If "
            "any product cannot take it (upcoming, out of stock, a flat "
            "amount not below its price) the request is a 400 with a "
            "`blocked` list of `{id, name, reason, message}` and nothing "
            "is changed. With `dry_run` the same report is returned as a "
            "200 and nothing is written. Requires "
            "`product_api.set_product_discount`."
        ),
        request=ProductBulkDiscountSerializer,
        responses={200: ProductBulkDiscountResultSerializer},
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='bulk-set-discount',
        filter_backends=[],
        pagination_class=None,
    )
    def bulk_set_discount(self, request):
        serializer = ProductBulkDiscountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            result = bulk_set_product_discount(
                product_ids=data['product_ids'],
                discount_type=data['discount_type'],
                discount_value=data['discount_value'],
                starts_at=data['starts_at'],
                ends_at=data['ends_at'],
                user=request.user,
                dry_run=data['dry_run'],
            )
        except BulkDiscountBlocked as blocked:
            return Response(
                {
                    'success': False,
                    'message': blocked.message,
                    'errors': {
                        'detail': blocked.message,
                        'blocked': blocked.blocked,
                    },
                },
                status=400,
            )
        return Response(ProductBulkDiscountResultSerializer(result).data)

    @extend_schema(
        summary="Bulk remove product discounts",
        description=(
            "Clears the discount of 1-100 products, all or nothing. "
            "Products without a discount are listed under `unchanged`. "
            "With `dry_run` nothing is written. Requires "
            "`product_api.set_product_discount`."
        ),
        request=ProductIdsSerializer,
        responses={200: ProductBulkDiscountRemoveResultSerializer},
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='bulk-remove-discount',
        filter_backends=[],
        pagination_class=None,
    )
    def bulk_remove_discount(self, request):
        serializer = ProductIdsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        result = bulk_remove_product_discount(
            product_ids=data['product_ids'],
            user=request.user,
            dry_run=data['dry_run'],
        )
        return Response(
            ProductBulkDiscountRemoveResultSerializer(result).data)

    @extend_schema(
        summary="Product categories",
        description=(
            "Returns the categories assigned to the requested "
            "products, looked up by `product_ids` or `slugs`. "
            "Exactly one query parameter is required; each accepts "
            "a single comma-separated list (?product_ids=1,2), "
            "de-duplicated while keeping request order. Repeated "
            "parameters are rejected. Passing "
            "both or neither returns 400; if any requested product "
            "is unknown the request returns 404. Response shape: "
            "`{success: true, data: [{product_id, product_slug, "
            "categories: [{id, name, slug}]}]}`; `categories` is "
            "empty when a product has no assigned categories."
        ),
        parameters=[ProductCategoriesQuerySerializer],
        request=None,
        responses={200: ProductCategoriesReportSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='categories',
        filter_backends=[],
        pagination_class=None,
    )
    def categories(self, request):
        query_serializer = ProductCategoriesQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)

        validated = query_serializer.validated_data
        data = get_product_categories(
            product_ids=validated.get('product_ids'),
            slugs=validated.get('slugs'),
        )
        serializer = ProductCategoriesReportSerializer({
            'success': True,
            'data': data,
        })
        return Response(serializer.data)

    @extend_schema(
        summary="Product attribute facets",
        description=(
            "Filterable attributes and their values for the products "
            "matching the same `categories`, `brands`, `search` and "
            "`attr_<attribute-slug>=<value-slug>,...` query as the "
            "product list, with the number of products each value "
            "matches. Counts are disjunctive: an attribute's own "
            "selection is ignored when counting that attribute. "
            "Selected values are always returned (`selected: true`), "
            "even with a count of 0."
        ),
        parameters=[
            OpenApiParameter(
                name="attr_<attribute-slug>",
                type=str,
                required=False,
                description=(
                    "Comma-separated value slugs of one attribute, "
                    "e.g. attr_ram-type=ddr4,ddr5."
                ),
            ),
        ],
        responses={200: AttributeFacetSerializer(many=True)},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='attribute-facets',
        filter_backends=[DjangoFilterBackend, filters.SearchFilter],
        pagination_class=None,
    )
    def attribute_facets(self, request):
        products = self.filter_queryset(
            Product.objects.filter(is_active=True)
        )
        facets = get_attribute_facets(
            product_queryset=products,
            selections=parse_attribute_selections(request.query_params),
        )
        return Response(AttributeFacetSerializer(facets, many=True).data)


class VariantFilter(django_filters.FilterSet):
    product = django_filters.NumberFilter(field_name='product__id')

    class Meta:
        model = ProductVariant
        fields = ['product']


@extend_schema(tags=["Products"])
class ProductVariantViewSet(viewsets.ModelViewSet):
    permission_classes = [ModelPermissionAccess]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_class = VariantFilter
    search_fields = ['sku', 'color', 'size', 'product__name']

    def get_queryset(self):
        return ProductVariant.objects.filter(
            is_active=True
        ).select_related('product').annotate(
            current_stock=Coalesce(
                Sum('movements__quantity'),
                Value(0),
                output_field=IntegerField()
            )
        ).order_by('sku', 'id')

    def get_serializer_class(self):
        if self.action == 'list':
            return ProductVariantListSerializer
        if self.action == 'retrieve':
            return ProductVariantDetailSerializer
        return ProductVariantCreateUpdateSerializer

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.is_active = False
        instance.save(update_fields=['is_active', 'updated_at'])
        return Response(status=status.HTTP_204_NO_CONTENT)
