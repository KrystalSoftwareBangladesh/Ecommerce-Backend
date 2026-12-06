# system_builder_api/views/v1/product_listing.py
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema, OpenApiParameter, \
    OpenApiTypes

from rest_framework import generics, filters
from rest_framework.permissions import AllowAny

from product_api.models import Product
from product_api.serializers import ProductListSerializer
from product_api.views.v1.product import ProductFilter, ProductOrderingFilter

from system_builder_api.models import Builder
from system_builder_api.services import get_step_eligible_products


@extend_schema(
    tags=["System Builder"],
    parameters=[
        OpenApiParameter(
            name="builder_slug",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.PATH,
            description="Builder ID or slug",
        ),
        OpenApiParameter(
            name="step_slug",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.PATH,
            description="Builder step ID or slug",
        ),
    ],
    description=(
        "Return the storefront-visible, purchasable products eligible "
        "for a builder step, resolved from its mapped categories "
        "(including descendants, where a mapping opts in)."
    ),
)
class BuilderStepProductListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = ProductListSerializer
    # Schema introspection calls get_queryset() without real URL kwargs;
    # this fallback is never used to serve an actual request.
    queryset = Product.objects.none()
    filter_backends = [
        DjangoFilterBackend,
        filters.SearchFilter,
        ProductOrderingFilter,
    ]
    filterset_class = ProductFilter
    search_fields = ['name']

    def _get_builder(self):
        lookup_value = self.kwargs["builder_slug"]
        queryset = Builder.objects.filter(
            is_active=True,
            deleted_at__isnull=True,
        )
        if lookup_value.isdigit():
            return get_object_or_404(queryset, pk=int(lookup_value))
        return get_object_or_404(queryset, slug=lookup_value)

    def _get_step(self, builder):
        lookup_value = self.kwargs["step_slug"]
        queryset = builder.steps.filter(
            is_active=True,
            deleted_at__isnull=True,
        )
        if lookup_value.isdigit():
            return get_object_or_404(queryset, pk=int(lookup_value))
        return get_object_or_404(queryset, slug=lookup_value)

    def get_queryset(self):
        builder = self._get_builder()
        step = self._get_step(builder)

        return get_step_eligible_products(
            step=step,
            user=self.request.user,
        )
