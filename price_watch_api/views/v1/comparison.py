# price_watch_api/views/v1/comparison.py
from django.shortcuts import get_object_or_404
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema

from EcommerceBackend.core.permission import ModelPermissionAccess

from price_watch_api.models import CompetitorProductLink
from price_watch_api.serializers import ProductPriceComparisonSerializer
from price_watch_api.services import get_product_price_comparison
from product_api.models import Product


@extend_schema(tags=["Price Watch"])
class ProductPriceComparisonViewSet(ModelPermissionAccess, viewsets.ViewSet):
    """
    Read-only price intelligence per product (admin only).

    `GET /api/v1/price-watch/products/{product_id}/prices/` returns our
    price next to every linked competitor's latest known price, with
    deltas, fetch status and freshness. Never public: competitor prices
    are internal data and must not leak to the storefront.
    """

    queryset = CompetitorProductLink.objects.filter(deleted_at__isnull=True)
    permission_classes = [ModelPermissionAccess]
    lookup_field = 'product_id'
    lookup_url_kwarg = 'product_id'
    # One comparison payload per product: no list machinery applies.
    filter_backends = []
    pagination_class = None

    @extend_schema(
        tags=["Price Watch"],
        responses={200: ProductPriceComparisonSerializer},
        description=(
            "Our price next to every linked competitor's latest known "
            "price (deltas, status, freshness). Blocked or stale "
            "competitors read as exactly that - never as a price "
            "(issue #808)."
        ),
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="prices",
    )
    def prices(self, request, product_id=None):
        product = get_object_or_404(
            Product, pk=product_id, is_active=True, deleted_at__isnull=True
        )
        data = get_product_price_comparison(product)
        return Response(ProductPriceComparisonSerializer(data).data)
