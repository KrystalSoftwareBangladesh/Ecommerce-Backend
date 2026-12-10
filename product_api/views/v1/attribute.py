# product_api/views/v1/attribute.py
from django.db.models import Count, Q
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema, OpenApiResponse

from rest_framework import viewsets, status
from rest_framework.filters import SearchFilter, OrderingFilter
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from product_api.models import Attribute, AttributeValue
from product_api.serializers import (
    AttributeListSerializer,
    AttributeDetailSerializer,
    AttributeCreateUpdateSerializer,
    AttributeValueListSerializer,
    AttributeValueDetailSerializer,
    AttributeValueCreateSerializer,
    AttributeValueUpdateSerializer,
)
from product_api.services import (
    delete_attribute,
    delete_attribute_value,
    get_or_create_attribute_value,
)


@extend_schema(tags=["Product Attributes"])
class AttributeViewSet(viewsets.ModelViewSet):
    """
    Admin management of product attributes (e.g. "RAM Type"). Customers
    read attributes through the product detail and the
    ``products/attribute-facets/`` endpoint.
    """

    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["is_filterable", "group"]
    search_fields = ["name", "group"]
    ordering_fields = ["display_order", "name", "created_at", "id"]
    ordering = ["display_order", "name", "id"]

    def get_queryset(self):
        return Attribute.objects.filter(deleted_at__isnull=True).annotate(
            values_count=Count(
                "values",
                filter=Q(values__deleted_at__isnull=True),
            ),
        )

    def get_serializer_class(self):
        if self.action == "list":
            return AttributeListSerializer
        if self.action in ("create", "update", "partial_update"):
            return AttributeCreateUpdateSerializer
        return AttributeDetailSerializer

    def perform_create(self, serializer):
        serializer.save(
            created_by=self.request.user, updated_by=self.request.user,
        )

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    def destroy(self, request, *args, **kwargs):
        delete_attribute(attribute=self.get_object(), user=request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=["Product Attributes"])
class AttributeValueViewSet(viewsets.ModelViewSet):
    """
    Admin management of attribute values. ``POST`` is get-or-create: a
    value matching an existing one (ignoring case, spaces, hyphens and
    underscores) returns that value with 200 instead of a duplicate.
    """

    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_fields = ["attribute"]
    search_fields = ["value"]
    ordering_fields = ["display_order", "numeric_value", "value", "id"]
    ordering = ["display_order", "numeric_value", "value", "id"]

    def get_queryset(self):
        return (
            AttributeValue.objects.filter(
                deleted_at__isnull=True,
                attribute__deleted_at__isnull=True,
            )
            .select_related("attribute")
            .annotate(
                product_count=Count(
                    "product_links",
                    filter=Q(product_links__product__is_active=True),
                ),
            )
        )

    def get_serializer_class(self):
        if self.action == "list":
            return AttributeValueListSerializer
        if self.action == "create":
            return AttributeValueCreateSerializer
        if self.action in ("update", "partial_update"):
            return AttributeValueUpdateSerializer
        return AttributeValueDetailSerializer

    @extend_schema(
        request=AttributeValueCreateSerializer,
        responses={
            201: AttributeValueDetailSerializer,
            200: OpenApiResponse(
                AttributeValueDetailSerializer,
                description="An equivalent value already existed.",
            ),
        },
    )
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        attribute_value, created = get_or_create_attribute_value(
            attribute=serializer.validated_data["attribute"],
            value=serializer.validated_data["value"],
            user=request.user,
        )
        instance = self.get_queryset().get(pk=attribute_value.pk)
        return Response(
            AttributeValueDetailSerializer(instance).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    def destroy(self, request, *args, **kwargs):
        delete_attribute_value(
            attribute_value=self.get_object(), user=request.user,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
