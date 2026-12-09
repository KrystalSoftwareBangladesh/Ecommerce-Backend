# product_question_api/views/v1/product_question.py
from django_filters.rest_framework import DjangoFilterBackend

import django_filters

from drf_spectacular.utils import extend_schema

from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from product_question_api.models import ProductQuestion
from product_question_api.serializers import (
    ProductQuestionAdminSerializer,
    ProductQuestionAnswerSerializer,
    ProductQuestionStaffCreateSerializer,
    ProductQuestionUpdateSerializer,
)
from product_question_api.services.product_question import (
    answer_question,
    create_staff_question,
    hide_question,
    publish_question,
)


class ProductQuestionFilter(django_filters.FilterSet):
    product = django_filters.NumberFilter(field_name="product_id")
    status = django_filters.CharFilter(field_name="status")
    source = django_filters.CharFilter(field_name="source")

    class Meta:
        model = ProductQuestion
        fields = ["product", "status", "source"]


@extend_schema(tags=["Product Questions"])
class ProductQuestionViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Staff management of product questions. Customers ask and read
    through `/api/v1/products/{id}/questions/`.

    Standard model permissions: `view` to list, `add` to create a
    staff FAQ (published with its answer), `change` to edit, answer,
    publish or hide, `delete` to remove (soft delete).
    """

    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    custom_permissions = {
        "answer": "change_productquestion",
        "publish": "change_productquestion",
        "hide": "change_productquestion",
    }
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_class = ProductQuestionFilter
    search_fields = [
        "question", "answer", "asker_name", "contact_email",
        "contact_phone", "product__name",
    ]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return ProductQuestion.objects.filter(
            is_active=True,
        ).select_related(
            "product", "asked_by", "answered_by",
        ).order_by("-created_at", "id")

    def get_serializer_class(self):
        if self.action == "create":
            return ProductQuestionStaffCreateSerializer
        if self.action == "partial_update":
            return ProductQuestionUpdateSerializer
        if self.action == "answer":
            return ProductQuestionAnswerSerializer
        return ProductQuestionAdminSerializer

    def _detail(self, product_question, status_code=status.HTTP_200_OK):
        return Response(
            ProductQuestionAdminSerializer(
                product_question,
                context=self.get_serializer_context(),
            ).data,
            status=status_code,
        )

    @extend_schema(
        request=ProductQuestionStaffCreateSerializer,
        responses={201: ProductQuestionAdminSerializer},
    )
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product_question = create_staff_question(
            user=request.user, **serializer.validated_data)
        return self._detail(product_question, status.HTTP_201_CREATED)

    @extend_schema(
        request=ProductQuestionUpdateSerializer,
        responses={200: ProductQuestionAdminSerializer},
    )
    def partial_update(self, request, *args, **kwargs):
        product_question = self.get_object()
        serializer = self.get_serializer(
            product_question, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=request.user)
        return self._detail(product_question)

    def perform_destroy(self, instance):
        instance.soft_delete()

    @extend_schema(
        request=ProductQuestionAnswerSerializer,
        responses={200: ProductQuestionAdminSerializer},
        description=(
            "Save the answer and publish the question. Requires "
            "`change_productquestion`."
        ),
    )
    @action(detail=True, methods=["post"])
    def answer(self, request, pk=None):
        product_question = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        answer_question(
            product_question=product_question,
            answer=serializer.validated_data["answer"],
            user=request.user,
        )
        return self._detail(product_question)

    @extend_schema(
        request=None,
        responses={200: ProductQuestionAdminSerializer},
        description=(
            "Show an answered question on the storefront. Requires "
            "`change_productquestion`."
        ),
    )
    @action(detail=True, methods=["post"])
    def publish(self, request, pk=None):
        product_question = self.get_object()
        publish_question(product_question=product_question, user=request.user)
        return self._detail(product_question)

    @extend_schema(
        request=None,
        responses={200: ProductQuestionAdminSerializer},
        description=(
            "Remove a question from the storefront without deleting it. "
            "Requires `change_productquestion`."
        ),
    )
    @action(detail=True, methods=["post"])
    def hide(self, request, pk=None):
        product_question = self.get_object()
        hide_question(product_question=product_question, user=request.user)
        return self._detail(product_question)
