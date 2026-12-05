# system_builder_api/views/v1/builder_step_category.py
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

from system_builder_api.models import BuilderStepCategory
from system_builder_api.serializers import (
    BuilderStepCategoryListSerializer,
    BuilderStepCategoryDetailSerializer,
    BuilderStepCategoryCreateSerializer,
    BuilderStepCategoryUpdateSerializer,
    BuilderStepCategoryReorderSerializer,
)
from system_builder_api.services import reorder_builder_step_category


class BuilderStepCategoryFilter(django_filters.FilterSet):
    builder_step = django_filters.NumberFilter(
        field_name="builder_step__id",
    )

    class Meta:
        model = BuilderStepCategory
        fields = ["builder_step", "is_active"]


@extend_schema(tags=["System Builder"])
class BuilderStepCategoryViewSet(
    CustomPermissionAccessMixin,
    viewsets.ModelViewSet,
):
    """
    Admin-only management of the category mappings for a builder
    step. Customers never call this directly - they only ever see the
    products it resolves to, via the step's ``products`` endpoint.
    """

    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    custom_permissions = {
        "reorder": "change_builderstepcategory",
    }

    queryset = BuilderStepCategory.objects.filter(
        deleted_at__isnull=True
    ).select_related("builder_step", "category")
    filter_backends = [DjangoFilterBackend]
    filterset_class = BuilderStepCategoryFilter

    def get_serializer_class(self):
        if self.action == "list":
            return BuilderStepCategoryListSerializer
        if self.action == "retrieve":
            return BuilderStepCategoryDetailSerializer
        if self.action == "create":
            return BuilderStepCategoryCreateSerializer
        if self.action in ("update", "partial_update"):
            return BuilderStepCategoryUpdateSerializer
        return BuilderStepCategoryDetailSerializer

    @extend_schema(
        tags=["System Builder"],
        request=BuilderStepCategoryCreateSerializer,
        responses={201: BuilderStepCategoryDetailSerializer},
        description=(
            "Create one category mapping for a builder step, or several "
            "at once. Send `category` (a single category id) for one "
            "mapping, which returns a single object, or `categories` "
            "(a list of category ids) to create multiple mappings in "
            "one call, which returns a JSON array of the created "
            "objects instead. Exactly one of the two must be given. "
            "`display_order` is only accepted with `category`; mappings "
            "created via `categories` are appended in the order given "
            "and can be reordered afterwards through the `reorder` "
            "action."
        ),
    )
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = serializer.save()

        if isinstance(result, list):
            data = BuilderStepCategoryDetailSerializer(
                result, many=True,
            ).data
        else:
            data = BuilderStepCategoryDetailSerializer(result).data

        return Response(data, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        mapping = self.get_object()
        mapping.soft_delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=["System Builder"],
        request=BuilderStepCategoryReorderSerializer,
        responses={200: BuilderStepCategoryDetailSerializer},
        description=(
            "Move a category mapping to a new position among the "
            "other mappings of the same builder step."
        ),
    )
    @action(detail=True, methods=["post"], url_path="reorder")
    def reorder(self, request, *args, **kwargs):
        mapping = self.get_object()

        serializer = BuilderStepCategoryReorderSerializer(
            data=request.data,
        )
        serializer.is_valid(raise_exception=True)

        mapping = reorder_builder_step_category(
            mapping=mapping,
            new_order=serializer.validated_data["display_order"],
            user=request.user,
        )

        return Response(
            BuilderStepCategoryDetailSerializer(mapping).data,
            status=status.HTTP_200_OK,
        )
