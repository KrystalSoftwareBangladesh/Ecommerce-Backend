# sms_api/views/v1/sms_log.py
from django_filters.rest_framework import DjangoFilterBackend

from drf_spectacular.utils import extend_schema

from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import CustomPermissionAccessMixin

from sms_api.constants import SmsType
from sms_api.filters import SmsLogFilter
from sms_api.models import SmsLog
from sms_api.serializers import SendTestSmsSerializer, SmsLogSerializer
from sms_api.services import SmsService, check_delivery


@extend_schema(tags=["SMS"])
class SmsLogViewSet(
    CustomPermissionAccessMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Read-only SMS log, a staff test send and a delivery check."""

    permission_classes = [IsAuthenticated]
    custom_permissions = {
        "list": "view_smslog",
        "retrieve": "view_smslog",
        "send_test": "send_test_sms",
        "check_status": "check_sms_delivery",
    }
    serializer_class = SmsLogSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter]
    filterset_class = SmsLogFilter
    search_fields = ["recipient", "provider_message_id"]

    def get_queryset(self):
        return SmsLog.objects.select_related("created_by").order_by(
            "-created_at"
        )

    def get_serializer_class(self):
        if self.action == "send_test":
            return SendTestSmsSerializer
        return SmsLogSerializer

    @extend_schema(
        request=SendTestSmsSerializer,
        responses={201: SmsLogSerializer},
        description=(
            "Queue one test SMS to `phone`. It is sent in the background; "
            "read the log for the outcome. Requires `sms_api.send_test_sms`."
        ),
    )
    @action(detail=False, methods=["post"], url_path="send-test")
    def send_test(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sms_log = SmsService.queue(
            sms_type=SmsType.TEST,
            recipient=serializer.validated_data["phone"],
            message=serializer.validated_data["message"],
            created_by=request.user,
            sender_type=serializer.validated_data["sender_type"],
        )
        return Response(
            SmsLogSerializer(sms_log).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        request=None,
        responses={200: SmsLogSerializer},
        description=(
            "Ask the gateway for this SMS's delivery report and store it "
            "raw in `delivery_report`. Requires "
            "`sms_api.check_sms_delivery`."
        ),
    )
    @action(detail=True, methods=["post"], url_path="check-status")
    def check_status(self, request, pk=None):
        sms_log = check_delivery(self.get_object())
        return Response(SmsLogSerializer(sms_log).data)
