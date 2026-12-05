# system_builder_api/views/v1/builder_step_group.py
import django_filters
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema

from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from system_builder_api.models import BuilderStepGroup
from system_builder_api.serializers import (
    BuilderStepGroupListSerializer,
    BuilderStepGroupDetailSerializer,
    BuilderStepGroupCreateSerializer,
    BuilderStepGroupUpdateSerializer,
)
from system_builder_api.services import delete_builder_step_group


class BuilderStepGroupFilter(django_filters.FilterSet):
    builder = django_filters.NumberFilter(field_name="builder__id")

    class Meta:
        model = BuilderStepGroup
        fields = ["builder", "is_active"]


@extend_schema(tags=["System Builder"])
class BuilderStepGroupViewSet(viewsets.ModelViewSet):
    """
    Admin-only management of a builder's step groups. Customers read a
    builder's active, ordered groups through ``BuilderViewSet.step_groups``.
    """

    permission_classes = [IsAuthenticated, ModelPermissionAccess]

    queryset = BuilderStepGroup.objects.filter(
        deleted_at__isnull=True
    ).select_related("builder")
    filter_backends = [DjangoFilterBackend]
    filterset_class = BuilderStepGroupFilter

    def get_serializer_class(self):
        if self.action == "list":
            return BuilderStepGroupListSerializer
        if self.action == "create":
            return BuilderStepGroupCreateSerializer
        if self.action in ("update", "partial_update"):
            return BuilderStepGroupUpdateSerializer
        return BuilderStepGroupDetailSerializer

    def destroy(self, request, *args, **kwargs):
        delete_builder_step_group(builder_step_group=self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)
