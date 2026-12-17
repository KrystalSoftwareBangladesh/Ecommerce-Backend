# email_api/views/v1/email_campaign.py
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from django_filters.rest_framework import DjangoFilterBackend

from drf_spectacular.utils import OpenApiParameter, extend_schema

from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from EcommerceBackend.core.permission import ModelPermissionAccess

from email_api.models import EmailCampaign
from email_api.serializers import (
    EmailCampaignPreviewSerializer,
    EmailCampaignSendSerializer,
    EmailCampaignSerializer,
    EmailCampaignSummarySerializer,
    EmailCampaignTestSendSerializer,
    EmailLogSerializer,
)
from email_api.services import campaign as campaign_service
from email_api.services import summary as summary_service


@extend_schema(tags=["Email"])
class EmailCampaignViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    Bulk promotional email campaigns. Standard model permissions for
    create, read and edit (a draft or scheduled one);
    `send_email_campaign` for `send`, `cancel` and `test-send`. There is
    no delete: a campaign is cancelled and stays as a record.
    """

    permission_classes = [ModelPermissionAccess]
    custom_permissions = {
        "send": "send_email_campaign",
        "cancel": "send_email_campaign",
        "test_send": "send_email_campaign",
    }
    serializer_class = EmailCampaignSerializer
    http_method_names = ["get", "post", "patch", "options"]
    filter_backends = [
        DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ["status", "audience_type"]
    search_fields = ["name"]
    ordering_fields = ["created_at", "scheduled_at", "started_at"]
    # Newest first. Explicit, because the progress counts in the queryset
    # make it a grouped query, which ignores `Meta.ordering`.
    ordering = ["-created_at", "-id"]

    def get_queryset(self):
        return campaign_service.with_progress(
            EmailCampaign.objects.prefetch_related(
                "customers", "contact_lists"))

    def perform_create(self, serializer):
        serializer.save(
            created_by=self.request.user, updated_by=self.request.user)

    def perform_update(self, serializer):
        # Lock the row and re-check, so an edit that raced with a send
        # (or with the dispatcher starting a scheduled campaign) cannot
        # write its stale state over a started campaign.
        with transaction.atomic():
            locked = EmailCampaign.objects.select_for_update().get(
                pk=serializer.instance.pk)
            if locked.status not in campaign_service.EDITABLE_STATUSES:
                raise ValidationError(
                    "Only a draft or scheduled campaign can be edited.")
            serializer.save(updated_by=self.request.user)

    def _data(self, pk):
        return self.get_serializer(self.get_queryset().get(pk=pk)).data

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "period", str, enum=list(summary_service.PERIODS),
                description=(
                    "Window: `today` (since local midnight), `7d` "
                    "(default), `30d` or `all`."),
            ),
        ],
        responses={200: EmailCampaignSummarySerializer},
        description=(
            "Campaigns by status, the next scheduled send and the "
            "messages sent and failed by campaigns in the period, for "
            "the summary cards. Requires `email_api.view_emailcampaign`."
        ),
    )
    @action(detail=False, methods=["get"], url_path="summary",
            filter_backends=[], pagination_class=None)
    def summary(self, request):
        period = summary_service.parse_period(
            request.query_params.get("period"))
        data = summary_service.campaign_summary(period)
        return Response(EmailCampaignSummarySerializer(data).data)

    @extend_schema(
        responses={200: EmailCampaignPreviewSerializer},
        description=(
            "Who would get the message right now: recipients, who is "
            "skipped and why, and sample subjects/bodies. Draft or "
            "scheduled campaigns only. Sends nothing."
        ),
    )
    @action(detail=True, methods=["get"], url_path="preview",
            filter_backends=[], pagination_class=None)
    def preview(self, request, pk=None):
        return Response(
            campaign_service.preview_campaign(self.get_object()))

    @extend_schema(
        request=EmailCampaignSendSerializer,
        responses={200: EmailCampaignSerializer},
        description=(
            "Send a draft campaign now, or schedule it with "
            "`scheduled_at`. A scheduled campaign can be given a new "
            "`scheduled_at` or sent now. The audience is fixed at that "
            "moment (when it starts, for a scheduled one) and is sent "
            "batch by batch. The response adds `warnings`. Requires "
            "`email_api.send_email_campaign`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="send",
            filter_backends=[], pagination_class=None)
    def send(self, request, pk=None):
        campaign = self.get_object()
        serializer = EmailCampaignSendSerializer(data=request.data)
        # A time without an offset is read in the store's timezone, the
        # same SMS_CAMPAIGN_TIMEZONE campaign emails already use for
        # their "today" summary window (see services/summary.py).
        with timezone.override(ZoneInfo(settings.SMS_CAMPAIGN_TIMEZONE)):
            serializer.is_valid(raise_exception=True)
        campaign, warnings = campaign_service.start_campaign(
            campaign.pk, request.user,
            scheduled_at=serializer.validated_data.get("scheduled_at"))
        return Response({**self._data(campaign.pk), "warnings": warnings})

    @extend_schema(
        request=None,
        responses={200: EmailCampaignSerializer},
        description=(
            "Stop a draft, scheduled or sending campaign. Customers not "
            "yet messaged are not messaged; a message already handed to "
            "the SMTP server cannot be recalled. Requires "
            "`email_api.send_email_campaign`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="cancel",
            filter_backends=[], pagination_class=None)
    def cancel(self, request, pk=None):
        campaign = self.get_object()
        campaign_service.cancel_campaign(campaign.pk, request.user)
        return Response(self._data(campaign.pk))

    @extend_schema(
        request=EmailCampaignTestSendSerializer,
        responses={201: EmailLogSerializer},
        description=(
            "Send the campaign text, filled in with your own name, to "
            "one address so you can see it before the real send. "
            "Requires `email_api.send_email_campaign`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="test-send",
            filter_backends=[], pagination_class=None)
    def test_send(self, request, pk=None):
        campaign = self.get_object()
        serializer = EmailCampaignTestSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        email_log = campaign_service.send_test(
            campaign, serializer.validated_data["email"], request.user)
        return Response(
            EmailLogSerializer(email_log).data,
            status=status.HTTP_201_CREATED)
