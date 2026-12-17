# email_api/views/v1/email_contact.py
from drf_spectacular.utils import extend_schema

from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from email_api.models import EmailDoNotMessage
from email_api.serializers import (
    EmailDoNotMessageSerializer,
    EmailDoNotMessageSummarySerializer,
)
from email_api.services import contacts as contact_service
from email_api.services import summary as summary_service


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
