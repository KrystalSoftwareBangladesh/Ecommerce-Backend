# sms_api/views/v1/sms_campaign.py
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

from sms_api.models import SmsCampaign
from sms_api.serializers import (
    SmsCampaignPreviewSerializer,
    SmsCampaignSendSerializer,
    SmsCampaignSerializer,
    SmsCampaignSummarySerializer,
    SmsCampaignTestSendSerializer,
    SmsLogSerializer,
)
from sms_api.services import campaign as campaign_service
from sms_api.services import summary as summary_service


@extend_schema(tags=["SMS"])
class SmsCampaignViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    """
    Bulk promotional SMS campaigns (issue #706). Standard model permissions
    for create, read and edit (a draft or scheduled one);
    `send_sms_campaign` for `send`, `cancel` and `test-send`. There is no
    delete: a campaign is cancelled and stays as a record.
    """

    permission_classes = [ModelPermissionAccess]
    custom_permissions = {
        "send": "send_sms_campaign",
        "cancel": "send_sms_campaign",
        "test_send": "send_sms_campaign",
    }
    serializer_class = SmsCampaignSerializer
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
            SmsCampaign.objects.prefetch_related(
                "customers", "contact_lists"))

    def perform_create(self, serializer):
        serializer.save(
            created_by=self.request.user, updated_by=self.request.user)

    def perform_update(self, serializer):
        # Lock the row and re-check, so an edit that raced with a send
        # (or with the dispatcher starting a scheduled campaign) cannot
        # write its stale state over a started campaign.
        with transaction.atomic():
            locked = SmsCampaign.objects.select_for_update().get(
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
                    "Window: `today` (since midnight in the campaign "
                    "timezone), `7d` (default), `30d` or `all`."),
            ),
        ],
        responses={200: SmsCampaignSummarySerializer},
        description=(
            "Campaigns by status, the next scheduled send and the messages "
            "sent and failed by campaigns in the period, for the summary "
            "cards. Requires `sms_api.view_smscampaign`."
        ),
    )
    @action(detail=False, methods=["get"], url_path="summary",
            filter_backends=[], pagination_class=None)
    def summary(self, request):
        period = summary_service.parse_period(
            request.query_params.get("period"))
        data = summary_service.campaign_summary(period)
        return Response(SmsCampaignSummarySerializer(data).data)

    @extend_schema(
        responses={200: SmsCampaignPreviewSerializer},
        description=(
            "Who would get the message right now: recipients, who is "
            "skipped and why, total SMS parts, sample messages and "
            "warnings (Unicode, quiet hours). Draft or scheduled "
            "campaigns only. Sends nothing."
        ),
    )
    @action(detail=True, methods=["get"], url_path="preview",
            filter_backends=[], pagination_class=None)
    def preview(self, request, pk=None):
        return Response(
            campaign_service.preview_campaign(self.get_object()))

    @extend_schema(
        request=SmsCampaignSendSerializer,
        responses={200: SmsCampaignSerializer},
        description=(
            "Send a draft campaign now, or schedule it with "
            "`scheduled_at`. A scheduled campaign can be given a new "
            "`scheduled_at` or sent now. The audience is fixed at that "
            "moment (when it starts, for a scheduled one) and is sent "
            "batch by batch. "
            "The response adds `warnings`. Requires "
            "`sms_api.send_sms_campaign`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="send",
            filter_backends=[], pagination_class=None)
    def send(self, request, pk=None):
        campaign = self.get_object()
        serializer = SmsCampaignSendSerializer(data=request.data)
        # A time without an offset is read in the campaign timezone.
        with timezone.override(ZoneInfo(settings.SMS_CAMPAIGN_TIMEZONE)):
            serializer.is_valid(raise_exception=True)
        campaign, warnings = campaign_service.start_campaign(
            campaign.pk, request.user,
            scheduled_at=serializer.validated_data.get("scheduled_at"))
        return Response({**self._data(campaign.pk), "warnings": warnings})

    @extend_schema(
        request=None,
        responses={200: SmsCampaignSerializer},
        description=(
            "Stop a draft, scheduled or sending campaign. Customers not "
            "yet messaged are not messaged; a message already handed to "
            "the gateway cannot be recalled. Requires "
            "`sms_api.send_sms_campaign`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="cancel",
            filter_backends=[], pagination_class=None)
    def cancel(self, request, pk=None):
        campaign = self.get_object()
        campaign_service.cancel_campaign(campaign.pk, request.user)
        return Response(self._data(campaign.pk))

    @extend_schema(
        request=SmsCampaignTestSendSerializer,
        responses={201: SmsLogSerializer},
        description=(
            "Send the campaign text, filled in with your own name, to one "
            "number so you can see it before the real send. Requires "
            "`sms_api.send_sms_campaign`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="test-send",
            filter_backends=[], pagination_class=None)
    def test_send(self, request, pk=None):
        campaign = self.get_object()
        serializer = SmsCampaignTestSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sms_log = campaign_service.send_test(
            campaign, serializer.validated_data["phone"], request.user)
        return Response(
            SmsLogSerializer(sms_log).data, status=status.HTTP_201_CREATED)
