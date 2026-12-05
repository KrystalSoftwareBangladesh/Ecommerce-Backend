# system_builder_api/views/v1/builder.py
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema, extend_schema_view, \
    OpenApiParameter, OpenApiTypes

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import (
    ModelPermissionAccess,
    PublicReadPermissionMixin,
)

from system_builder_api.models import Builder
from system_builder_api.serializers import (
    BuilderListSerializer,
    BuilderDetailSerializer,
    BuilderCreateSerializer,
    BuilderUpdateSerializer,
    BuilderStepListSerializer,
    BuilderStepGroupListSerializer,
)
from system_builder_api.services import delete_builder


BUILDER_LOOKUP_PARAMETER = OpenApiParameter(
    name="slug",
    type=OpenApiTypes.STR,
    location=OpenApiParameter.PATH,
    description="Builder ID or slug",
)


@extend_schema(tags=["System Builder"])
@extend_schema_view(
    retrieve=extend_schema(parameters=[BUILDER_LOOKUP_PARAMETER]),
)
class BuilderViewSet(PublicReadPermissionMixin, viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    public_actions = PublicReadPermissionMixin.public_actions + [
        "steps", "step_groups",
    ]

    queryset = Builder.objects.filter(deleted_at__isnull=True)
    lookup_field = "slug"
    lookup_url_kwarg = "slug"
    lookup_value_regex = r"[^/]+"

    def get_object(self):
        lookup_value = self.kwargs[
            self.lookup_url_kwarg or self.lookup_field
        ]

        queryset = self.filter_queryset(self.get_queryset())

        if lookup_value.isdigit():
            obj = get_object_or_404(queryset, pk=int(lookup_value))
        else:
            obj = get_object_or_404(queryset, slug=lookup_value)

        self.check_object_permissions(self.request, obj)
        return obj

    def get_queryset(self):
        qs = super().get_queryset()
        if self.action in ("steps", "step_groups"):
            return qs.filter(is_active=True)
        if self.action in ("list", "retrieve"):
            user = self.request.user
            if not (
                user.is_authenticated
                and user.has_perm("system_builder_api.view_builder")
            ):
                qs = qs.filter(is_active=True)
        return qs

    def get_serializer_class(self):
        if self.action == "list":
            return BuilderListSerializer
        if self.action == "retrieve":
            return BuilderDetailSerializer
        if self.action == "create":
            return BuilderCreateSerializer
        if self.action in ("update", "partial_update"):
            return BuilderUpdateSerializer
        return BuilderDetailSerializer

    def destroy(self, request, *args, **kwargs):
        builder = self.get_object()
        delete_builder(builder=builder)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=["System Builder"],
        parameters=[BUILDER_LOOKUP_PARAMETER],
        responses={200: BuilderStepListSerializer(many=True)},
        description=(
            "Return the active, ordered steps of a builder."
        ),
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="steps",
        pagination_class=None,
        filter_backends=[],
    )
    def steps(self, request, slug=None):
        builder = self.get_object()

        steps = builder.steps.filter(
            is_active=True,
            deleted_at__isnull=True,
        ).order_by("display_order", "name", "id")

        serializer = BuilderStepListSerializer(steps, many=True)
        return Response(serializer.data)

    @extend_schema(
        tags=["System Builder"],
        parameters=[BUILDER_LOOKUP_PARAMETER],
        responses={200: BuilderStepGroupListSerializer(many=True)},
        description=(
            "Return the active, ordered step groups of a builder. Steps "
            "reference their group by id; a step without one is ungrouped."
        ),
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="step-groups",
        pagination_class=None,
        filter_backends=[],
    )
    def step_groups(self, request, slug=None):
        builder = self.get_object()

        groups = builder.step_groups.filter(
            is_active=True,
            deleted_at__isnull=True,
        ).order_by("display_order", "name", "id")

        serializer = BuilderStepGroupListSerializer(groups, many=True)
        return Response(serializer.data)
