# sms_api/views/v1/sms_template.py
from django.db import transaction

from drf_spectacular.utils import extend_schema

from rest_framework import filters, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from sms_api.models import SmsTemplate
from sms_api.serializers import (
    SmsTemplatePreviewRequestSerializer,
    SmsTemplatePreviewSerializer,
    SmsTemplateSerializer,
)
from sms_api.services import templates


@extend_schema(tags=["SMS"])
class SmsTemplateViewSet(viewsets.ModelViewSet):
    """
    SMS templates for campaigns (issue #704). Standard model permissions
    (`sms_api.view/add/change/delete_smstemplate`); delete is a soft delete.
    `preview` renders any body with a sample name and reports its SMS size.
    """

    permission_classes = [ModelPermissionAccess]
    serializer_class = SmsTemplateSerializer
    http_method_names = ["get", "post", "patch", "delete", "options"]
    filter_backends = [filters.SearchFilter]
    search_fields = ["name", "body"]

    def get_queryset(self):
        return SmsTemplate.objects.filter(is_active=True)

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
        tags=["SMS"],
        request=SmsTemplatePreviewRequestSerializer,
        responses={200: SmsTemplatePreviewSerializer},
        description=(
            "Render a message body for a sample customer (a missing name "
            "becomes 'Customer') and report its characters, encoding and "
            "SMS parts. Sends nothing and saves nothing."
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
        serializer = SmsTemplatePreviewRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        message = templates.render_message(
            data["body"],
            first_name=data.get("first_name"),
            full_name=data.get("full_name") or data.get("first_name"),
        )
        return Response({
            "message": message, **templates.describe_sms(message)})
