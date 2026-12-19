# price_watch_api/views/v1/competitor.py
from rest_framework import status, viewsets
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema

from EcommerceBackend.core.permission import ModelPermissionAccess

from price_watch_api.models import Competitor
from price_watch_api.serializers import (
    CompetitorCreateUpdateSerializer,
    CompetitorDetailSerializer,
    CompetitorListSerializer,
)


@extend_schema(tags=["Price Watch"])
class CompetitorViewSet(ModelPermissionAccess, viewsets.ModelViewSet):
    """
    Competitor shops whose prices are watched.

    Competitors are data: this shared codebase hardcodes no store.
    """

    queryset = Competitor.objects.filter(deleted_at__isnull=True)
    permission_classes = [ModelPermissionAccess]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ['is_active', 'fetcher_type']
    search_fields = ['name', 'website']
    ordering_fields = ['name', 'created_at', 'id']
    ordering = ['name']

    def get_serializer_class(self):
        if self.action == 'list':
            return CompetitorListSerializer
        elif self.action == 'retrieve':
            return CompetitorDetailSerializer
        return CompetitorCreateUpdateSerializer

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.soft_delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
