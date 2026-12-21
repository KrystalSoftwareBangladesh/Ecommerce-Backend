# price_watch_api/views/v1/competitor_link.py
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema

from EcommerceBackend.core.permission import ModelPermissionAccess

from price_watch_api.models import CompetitorProductLink
from price_watch_api.serializers import (
    CompetitorPriceSnapshotSerializer,
    CompetitorProductLinkCreateUpdateSerializer,
    CompetitorProductLinkDetailSerializer,
    CompetitorProductLinkListSerializer,
    RefreshQueuedSerializer,
)
from price_watch_api.tasks import refresh_link_task


@extend_schema(tags=["Price Watch"])
class CompetitorProductLinkViewSet(
    ModelPermissionAccess, viewsets.ModelViewSet
):
    """
    Competitor product pages linked to our products.

    Creating or editing a link never fetches a price: the link becomes
    due and the background task fetches it in its own free-time window
    (issue #808).
    """

    queryset = CompetitorProductLink.objects.filter(deleted_at__isnull=True)
    permission_classes = [ModelPermissionAccess]
    custom_permissions = {
        "refresh": "refresh_competitor_prices",
    }
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['product', 'competitor', 'is_active']
    search_fields = ['url', 'product__name', 'competitor__name']
    ordering_fields = ['created_at', 'id']
    ordering = ['id']

    def get_queryset(self):
        return (
            CompetitorProductLink.objects.filter(deleted_at__isnull=True)
            .select_related('product', 'competitor')
            .prefetch_related('price_snapshots')
        )

    def get_serializer_class(self):
        if self.action == 'list':
            return CompetitorProductLinkListSerializer
        elif self.action == 'retrieve':
            return CompetitorProductLinkDetailSerializer
        return CompetitorProductLinkCreateUpdateSerializer

    def perform_create(self, serializer):
        serializer.save(
            created_by=self.request.user,
            updated_by=self.request.user,
        )

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.updated_by = request.user
        instance.save(update_fields=['updated_by', 'updated_at'])
        instance.soft_delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=["Price Watch"],
        request=None,
        responses={202: RefreshQueuedSerializer},
        description=(
            "Queue a background re-fetch of this competitor product's "
            "price. The fetch never happens inside the request; the "
            "shared rate limits and the per-domain circuit breaker "
            "still apply (issue #808)."
        ),
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="refresh",
        filter_backends=[],
        pagination_class=None,
    )
    def refresh(self, request, pk=None):
        link = self.get_object()
        refresh_link_task.delay(link.pk)
        return Response(
            {'link': link.pk, 'status': 'queued'},
            status=status.HTTP_202_ACCEPTED,
        )

    @extend_schema(
        tags=["Price Watch"],
        responses={200: CompetitorPriceSnapshotSerializer(many=True)},
        description=(
            "The link's fetch history - every attempt, failures "
            "included, newest first (issue #808)."
        ),
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="snapshots",
    )
    def snapshots(self, request, pk=None):
        link = self.get_object()
        queryset = link.price_snapshots.all()
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = CompetitorPriceSnapshotSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        serializer = CompetitorPriceSnapshotSerializer(
            queryset, many=True
        )
        return Response(serializer.data)
