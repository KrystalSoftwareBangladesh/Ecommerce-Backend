# email_api/views/v1/email_log.py
from django_filters.rest_framework import DjangoFilterBackend

from drf_spectacular.utils import OpenApiParameter, extend_schema

from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import CustomPermissionAccessMixin

from email_api.constants import EmailType
from email_api.filters import EmailLogFilter
from email_api.models.email_log import EmailLog
from email_api.serializers import (
    EmailLogSerializer,
    EmailMessageSummarySerializer,
    SendTestEmailSerializer,
)
from email_api.services.email import EmailService
from email_api.services import summary as summary_service
from email_api.services.templates import email_sender_label


@extend_schema(tags=["Email"])
class EmailLogViewSet(
    CustomPermissionAccessMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """
    Read-only email log and a staff test send (mirrors `SmsLogViewSet`).
    No delivery-status check: unlike the SMS gateway, direct SMTP has no
    delivery-report endpoint to poll.
    """

    permission_classes = [IsAuthenticated]
    custom_permissions = {
        "list": "view_emaillog",
        "retrieve": "view_emaillog",
        "send_test": "send_test_email",
        "summary": "view_emaillog",
    }
    serializer_class = EmailLogSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_class = EmailLogFilter
    search_fields = ["recipient", "subject", "provider_message_id"]

    def get_queryset(self):
        return EmailLog.objects.order_by("-created_at")

    def get_serializer_class(self):
        if self.action == "send_test":
            return SendTestEmailSerializer
        return EmailLogSerializer

    @extend_schema(
        request=SendTestEmailSerializer,
        responses={201: EmailLogSerializer},
        description=(
            "Queue one test email to `recipient`. It is sent in the "
            "background; read the log for the outcome. Requires "
            "`email_api.send_test_email`."
        ),
    )
    @action(detail=False, methods=["post"], url_path="send-test")
    def send_test(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        store = email_sender_label()
        subject = data.get("subject") or f"Test email from {store}"
        body = data.get("body") or f"Test email from {store}."
        email_log = EmailService.queue(
            email_type=EmailType.TEST,
            recipient=data["recipient"],
            subject=subject,
            html_body=f"<p>{body}</p>",
            text_body=body,
        )
        return Response(
            EmailLogSerializer(email_log).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "period", str, enum=list(summary_service.PERIODS),
                description=(
                    "Window: `today` (since midnight in the campaign "
                    "timezone), `7d` (default), `30d` or `all`."),
            ),
        ],
        responses={200: EmailMessageSummarySerializer},
        description=(
            "Counts by status for the summary cards. Follows the list's "
            "`email_type`, `provider` and `search` filters but ignores "
            "`status`, so choosing a status never zeroes the other "
            "cards. Requires `email_api.view_emaillog`."
        ),
    )
    @action(detail=False, methods=["get"], url_path="summary",
            filter_backends=[], pagination_class=None)
    def summary(self, request):
        period = summary_service.parse_period(
            request.query_params.get("period"))
        params = request.query_params.copy()
        params.pop("status", None)
        log_filter = EmailLogFilter(
            params, queryset=self.get_queryset(), request=request)
        if not log_filter.is_valid():
            raise ValidationError(log_filter.errors)
        queryset = filters.SearchFilter().filter_queryset(
            request, log_filter.qs, self)
        data = summary_service.message_summary(queryset, period)
        return Response(EmailMessageSummarySerializer(data).data)
