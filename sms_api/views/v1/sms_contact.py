# sms_api/views/v1/sms_contact.py
from django.db.models import Count, Q

from drf_spectacular.utils import extend_schema

from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from sms_api.models import SmsContact, SmsContactList, SmsDoNotMessage
from sms_api.serializers import (
    SmsContactAppendSerializer,
    SmsContactImportPreviewSerializer,
    SmsContactImportReportSerializer,
    SmsContactListCreateSerializer,
    SmsContactListSerializer,
    SmsContactListSummarySerializer,
    SmsContactSerializer,
    SmsDoNotMessageSerializer,
    SmsDoNotMessageSummarySerializer,
)
from sms_api.services import contacts as contact_service
from sms_api.services import summary as summary_service


@extend_schema(tags=["SMS"])
class SmsContactListViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Imported contact lists for SMS campaigns (issue #708). Standard model
    permissions (`sms_api.view/add/change/delete_smscontactlist`): creating
    a list needs `add`, appending numbers needs `change`. Importing needs
    `consent_confirmed: true`. Send a CSV or .xlsx file (`file`, multipart) or
    pasted `text`; the header row is optional (`phone`, `name`).
    """

    permission_classes = [ModelPermissionAccess]
    custom_permissions = {
        "append": "change_smscontactlist",
        "append_preview": "change_smscontactlist",
    }
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    serializer_class = SmsContactListSerializer
    http_method_names = ["get", "post", "delete", "options"]
    filter_backends = [filters.SearchFilter]
    search_fields = ["name", "source"]

    def get_queryset(self):
        return SmsContactList.objects.filter(is_active=True).annotate(
            contact_count=Count("contacts"))

    def create(self, request, *args, **kwargs):
        serializer = SmsContactListCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        contact_list, report = contact_service.create_contact_list(
            name=data["name"], source=data["source"],
            consent_confirmed=data["consent_confirmed"], text=data["text"],
            user=request.user, add_leading_zero=data["add_leading_zero"])
        listed = self.get_queryset().get(pk=contact_list.pk)
        return Response(
            {**SmsContactListSerializer(listed).data, "import": report},
            status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        contact_service.delete_contact_list(instance, self.request.user)

    @extend_schema(
        request=SmsContactImportPreviewSerializer,
        responses={200: SmsContactImportReportSerializer},
        description=(
            "What importing this file or text would do: valid, duplicate "
            "and invalid numbers (with row numbers), numbers on the "
            "do-not-message list and numbers that are already customers. "
            "Saves nothing."
        ),
    )
    @action(detail=False, methods=["post"], url_path="import-preview",
            filter_backends=[], pagination_class=None)
    def import_preview(self, request):
        serializer = SmsContactImportPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return Response(contact_service.import_preview(
            data["text"], add_leading_zero=data["add_leading_zero"]))

    @extend_schema(
        operation_id="sms_contact_lists_append_preview",
        request=SmsContactImportPreviewSerializer,
        responses={200: SmsContactImportReportSerializer},
        description=(
            "Like `import-preview`, for adding to this list: numbers "
            "already in it are not counted again. Saves nothing."
        ),
    )
    @action(detail=True, methods=["post"], url_path="import-preview",
            filter_backends=[], pagination_class=None)
    def append_preview(self, request, pk=None):
        contact_list = self.get_object()
        serializer = SmsContactImportPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return Response(contact_service.import_preview(
            data["text"], contact_list, data["add_leading_zero"]))

    @extend_schema(
        request=SmsContactAppendSerializer,
        responses={200: SmsContactImportReportSerializer},
        description=(
            "Add numbers to this list from a file or pasted text. Needs "
            "`consent_confirmed: true`, which is recorded on each added "
            "contact with who, when and the optional `source`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="import",
            filter_backends=[], pagination_class=None)
    def append(self, request, pk=None):
        contact_list = self.get_object()
        serializer = SmsContactAppendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        report = contact_service.append_contacts(
            contact_list, data["consent_confirmed"], data["text"],
            request.user, data["add_leading_zero"], data["source"])
        return Response(report)

    @extend_schema(
        responses={200: SmsContactSerializer(many=True)},
        description=(
            "The numbers in this list, with `?search=` on number or name."
        ),
    )
    @extend_schema(
        responses={200: SmsContactListSummarySerializer},
        description=(
            "Number of imported lists and of numbers in them, for the "
            "summary cards. Requires `sms_api.view_smscontactlist`."
        ),
    )
    @action(detail=False, methods=["get"], url_path="summary",
            filter_backends=[], pagination_class=None)
    def summary(self, request):
        return Response(SmsContactListSummarySerializer(
            summary_service.contact_list_summary()).data)

    # No filter backend: `get_object()` would apply `?search=` to the
    # lists themselves; the search below is on the contacts.
    @action(detail=True, methods=["get"], url_path="contacts",
            filter_backends=[])
    def contacts(self, request, pk=None):
        contact_list = self.get_object()
        queryset = SmsContact.objects.filter(contact_list=contact_list)
        term = (request.query_params.get("search") or "").strip()
        if term:
            queryset = queryset.filter(
                Q(phone__icontains=term) | Q(name__icontains=term))
        page = self.paginate_queryset(queryset.order_by("id"))
        return self.get_paginated_response(
            SmsContactSerializer(page, many=True).data)


@extend_schema(tags=["SMS"])
class SmsDoNotMessageViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Numbers that never get promotional SMS (issue #708): customers and
    imported contacts alike. Standard model permissions
    (`sms_api.view/add/delete_smsdonotmessage`). Transactional SMS are
    never affected.
    """

    permission_classes = [ModelPermissionAccess]
    serializer_class = SmsDoNotMessageSerializer
    http_method_names = ["get", "post", "delete", "options"]
    filter_backends = [filters.SearchFilter]
    search_fields = ["phone", "note"]

    def get_queryset(self):
        return SmsDoNotMessage.objects.all()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entry = contact_service.add_do_not_message(
            serializer.validated_data["phone"],
            serializer.validated_data.get("note", ""), request.user)
        return Response(
            SmsDoNotMessageSerializer(entry).data,
            status=status.HTTP_201_CREATED)

    @extend_schema(
        responses={200: SmsDoNotMessageSummarySerializer},
        description=(
            "Blocked numbers and customers who opted out of promotional "
            "SMS, for the summary cards. Requires "
            "`sms_api.view_smsdonotmessage`."
        ),
    )
    @action(detail=False, methods=["get"], url_path="summary",
            filter_backends=[], pagination_class=None)
    def summary(self, request):
        return Response(SmsDoNotMessageSummarySerializer(
            summary_service.do_not_message_summary()).data)
