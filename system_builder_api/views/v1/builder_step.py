# system_builder_api/views/v1/builder_step.py
import django_filters
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import (
    CustomPermissionAccessMixin,
    ModelPermissionAccess,
)

from system_builder_api.models import BuilderStep
from system_builder_api.serializers import (
    BuilderStepListSerializer,
    BuilderStepDetailSerializer,
    BuilderStepCreateSerializer,
    BuilderStepUpdateSerializer,
    BuilderStepReorderSerializer,
)
from system_builder_api.services import (
    delete_builder_step,
    reorder_builder_step,
)


class BuilderStepFilter(django_filters.FilterSet):
    builder = django_filters.NumberFilter(field_name="builder__id")

    class Meta:
        model = BuilderStep
        fields = ["builder", "is_active"]


@extend_schema(tags=["System Builder"])
class BuilderStepViewSet(
    CustomPermissionAccessMixin,
    viewsets.ModelViewSet,
):
    """
    Admin-only management of a builder's steps. Customers never call
    this directly - they read a builder's active, ordered steps
    through ``BuilderViewSet.steps`` instead.
    """

    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    custom_permissions = {
        "reorder": "change_builderstep",
    }

    queryset = BuilderStep.objects.filter(
        deleted_at__isnull=True
    ).select_related("builder")
    filter_backends = [DjangoFilterBackend]
    filterset_class = BuilderStepFilter

    def get_serializer_class(self):
        if self.action == "list":
            return BuilderStepListSerializer
        if self.action == "retrieve":
            return BuilderStepDetailSerializer
        if self.action == "create":
            return BuilderStepCreateSerializer
        if self.action in ("update", "partial_update"):
            return BuilderStepUpdateSerializer
        return BuilderStepDetailSerializer

    def destroy(self, request, *args, **kwargs):
        builder_step = self.get_object()
        delete_builder_step(builder_step=builder_step)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=["System Builder"],
        request=BuilderStepReorderSerializer,
        responses={200: BuilderStepDetailSerializer},
        description="Move a step to a new position among its siblings.",
    )
    @action(detail=True, methods=["post"], url_path="reorder")
    def reorder(self, request, *args, **kwargs):
        builder_step = self.get_object()

        serializer = BuilderStepReorderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        builder_step = reorder_builder_step(
            builder_step=builder_step,
            new_order=serializer.validated_data["display_order"],
            user=request.user,
        )

        return Response(
            BuilderStepDetailSerializer(builder_step).data,
            status=status.HTTP_200_OK,
        )
