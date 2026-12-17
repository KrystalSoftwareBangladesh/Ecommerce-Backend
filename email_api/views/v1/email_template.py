# email_api/views/v1/email_template.py
from django.db import transaction

from drf_spectacular.utils import extend_schema

from rest_framework import filters, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from email_api.models import EmailTemplate
from email_api.serializers import (
    EmailTemplatePreviewRequestSerializer,
    EmailTemplatePreviewSerializer,
    EmailTemplateSerializer,
)
from email_api.services import templates


@extend_schema(tags=["Email"])
class EmailTemplateViewSet(viewsets.ModelViewSet):
    """
    Email templates for campaigns. Standard model permissions
    (`email_api.view/add/change/delete_emailtemplate`); delete is a soft
    delete. `preview` renders a subject/body with a sample name; sends and
    saves nothing.
    """

    permission_classes = [ModelPermissionAccess]
    serializer_class = EmailTemplateSerializer
    http_method_names = ["get", "post", "patch", "delete", "options"]
    filter_backends = [filters.SearchFilter]
    search_fields = ["name", "subject", "body"]

    def get_queryset(self):
        return EmailTemplate.objects.filter(is_active=True)

    def perform_create(self, serializer):
        serializer.save(
            created_by=self.request.user, updated_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @transaction.atomic
    def perform_destroy(self, instance):
        instance.updated_by = self.request.user
        instance.save(update_fields=["updated_by", "updated_at"])
        instance.soft_delete()

    @extend_schema(
        tags=["Email"],
        request=EmailTemplatePreviewRequestSerializer,
        responses={200: EmailTemplatePreviewSerializer},
        description=(
            "Render a subject and body for a sample customer (a missing "
            "name becomes 'Customer'). Sends nothing and saves nothing."
        ),
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="preview",
        filter_backends=[],
        pagination_class=None,
    )
    def preview(self, request):
        serializer = EmailTemplatePreviewRequestSerializer(
            data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        first_name = data.get("first_name")
        full_name = data.get("full_name") or first_name
        return Response({
            "subject": templates.render_message(
                data["subject"],
                first_name=first_name, full_name=full_name),
            "body": templates.render_message(
                data["body"],
                first_name=first_name, full_name=full_name),
        })
