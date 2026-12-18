# email_api/views/v1/email_contact.py
from django.db.models import Count, Q

from drf_spectacular.utils import extend_schema

from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from email_api.models import EmailContact, EmailContactList, EmailDoNotMessage
from email_api.serializers import (
    EmailContactImportPreviewSerializer,
    EmailContactImportReportSerializer,
    EmailContactImportSerializer,
    EmailContactListCreateSerializer,
    EmailContactListSerializer,
    EmailContactListSummarySerializer,
    EmailContactSerializer,
    EmailDoNotMessageSerializer,
    EmailDoNotMessageSummarySerializer,
)
from email_api.services import contacts as contact_service
from email_api.services import summary as summary_service


@extend_schema(tags=["Email"])
class EmailContactListViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Imported contact lists for email campaigns (mirrors
    `SmsContactListViewSet`). Standard model permissions
    (`email_api.view/add/change/delete_emailcontactlist`): creating a
    list needs `add`, appending addresses needs `change`. Importing needs
    `consent_confirmed: true`. Send a CSV or .xlsx file (`file`,
    multipart) or pasted `text`; the header row is optional (`email`,
    `name`).
    """

    permission_classes = [ModelPermissionAccess]
    custom_permissions = {
        "append": "change_emailcontactlist",
        "append_preview": "change_emailcontactlist",
    }
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    serializer_class = EmailContactListSerializer
    http_method_names = ["get", "post", "delete", "options"]
    filter_backends = [filters.SearchFilter]
    search_fields = ["name", "source"]

    def get_queryset(self):
        return EmailContactList.objects.filter(is_active=True).annotate(
            contact_count=Count("contacts"))

    def create(self, request, *args, **kwargs):
        serializer = EmailContactListCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        contact_list, report = contact_service.create_contact_list(
            name=data["name"], source=data["source"],
            consent_confirmed=data["consent_confirmed"], text=data["text"],
            user=request.user)
        listed = self.get_queryset().get(pk=contact_list.pk)
        return Response(
            {**EmailContactListSerializer(listed).data, "import": report},
            status=status.HTTP_201_CREATED)

    def perform_destroy(self, instance):
        contact_service.delete_contact_list(instance, self.request.user)

    @extend_schema(
        request=EmailContactImportPreviewSerializer,
        responses={200: EmailContactImportReportSerializer},
        description=(
            "What importing this file or text would do: valid, duplicate "
            "and invalid addresses (with row numbers), addresses on the "
            "do-not-email list and addresses that are already customers. "
            "Saves nothing."
        ),
    )
    @action(detail=False, methods=["post"], url_path="import-preview",
            filter_backends=[], pagination_class=None)
    def import_preview(self, request):
        serializer = EmailContactImportPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return Response(contact_service.import_preview(data["text"]))

    @extend_schema(
        operation_id="email_contact_lists_append_preview",
        request=EmailContactImportPreviewSerializer,
        responses={200: EmailContactImportReportSerializer},
        description=(
            "Like `import-preview`, for adding to this list: addresses "
            "already in it are not counted again. Saves nothing."
        ),
    )
    @action(detail=True, methods=["post"], url_path="import-preview",
            filter_backends=[], pagination_class=None)
    def append_preview(self, request, pk=None):
        contact_list = self.get_object()
        serializer = EmailContactImportPreviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        return Response(contact_service.import_preview(
            data["text"], contact_list))

    @extend_schema(
        request=EmailContactImportSerializer,
        responses={200: EmailContactImportReportSerializer},
        description=(
            "Add addresses to this list from a file or pasted text. "
            "Needs `consent_confirmed: true`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="import",
            filter_backends=[], pagination_class=None)
    def append(self, request, pk=None):
        contact_list = self.get_object()
        serializer = EmailContactImportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        report = contact_service.append_contacts(
            contact_list, data["consent_confirmed"], data["text"],
            request.user)
        return Response(report)

    @extend_schema(
        responses={200: EmailContactListSummarySerializer},
        description=(
            "Number of imported lists and of addresses in them, for the "
            "summary cards. Requires "
            "`email_api.view_emailcontactlist`."
        ),
    )
    @action(detail=False, methods=["get"], url_path="summary",
            filter_backends=[], pagination_class=None)
    def summary(self, request):
        return Response(EmailContactListSummarySerializer(
            summary_service.contact_list_summary()).data)

    # No filter backend: `get_object()` would apply `?search=` to the
    # lists themselves; the search below is on the contacts.
    @action(detail=True, methods=["get"], url_path="contacts",
            filter_backends=[])
    def contacts(self, request, pk=None):
        contact_list = self.get_object()
        queryset = EmailContact.objects.filter(contact_list=contact_list)
        term = (request.query_params.get("search") or "").strip()
        if term:
            queryset = queryset.filter(
                Q(email__icontains=term) | Q(name__icontains=term))
        page = self.paginate_queryset(queryset.order_by("id"))
        return self.get_paginated_response(
            EmailContactSerializer(page, many=True).data)


@extend_schema(tags=["Email"])
class EmailDoNotMessageViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Addresses that never get promotional email (mirrors
    `SmsDoNotMessageViewSet`): customers and imported contacts alike.
    Standard model permissions
    (`email_api.view/add/delete_emaildonotmessage`). Transactional email
    is never affected.
    """

    permission_classes = [ModelPermissionAccess]
    serializer_class = EmailDoNotMessageSerializer
    http_method_names = ["get", "post", "delete", "options"]
    filter_backends = [filters.SearchFilter]
    search_fields = ["email", "note"]

    def get_queryset(self):
        return EmailDoNotMessage.objects.all()

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        entry = contact_service.add_do_not_email(
            serializer.validated_data["email"],
            serializer.validated_data.get("note", ""), request.user)
        return Response(
            EmailDoNotMessageSerializer(entry).data,
            status=status.HTTP_201_CREATED)

    @extend_schema(
        responses={200: EmailDoNotMessageSummarySerializer},
        description=(
            "Blocked addresses and customers who opted out of promotional "
            "email, for the summary cards. Requires "
            "`email_api.view_emaildonotmessage`."
        ),
    )
    @action(detail=False, methods=["get"], url_path="summary",
            filter_backends=[], pagination_class=None)
    def summary(self, request):
        return Response(EmailDoNotMessageSummarySerializer(
            summary_service.do_not_email_summary()).data)
