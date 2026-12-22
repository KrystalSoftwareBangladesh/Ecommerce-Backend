# analytics_api/views/v1/analytics.py
from drf_spectacular.utils import extend_schema, OpenApiParameter
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from EcommerceBackend.core.permission import CustomPermissionAccessMixin
from analytics_api.models import VisitorHeartbeat

from analytics_api.serializers import (
    VisitorHeartbeatSerializer,
    LiveVisitorsSerializer,
    TrafficReportQuerySerializer,
    TrafficReportSerializer,
)
from analytics_api.services import (
    record_heartbeat,
    get_live_visitor_count,
    get_traffic_report,
)


class AnalyticsViewSet(CustomPermissionAccessMixin, viewsets.GenericViewSet):
    """Reporting-only endpoints with no single CRUD resource behind them."""

    permission_classes = [IsAuthenticated]
    queryset = VisitorHeartbeat.objects.all()
    # Both reports are back-office data: a signed-in customer must not
    # read them (issue #872). The heartbeat stays public.
    custom_permissions = {
        'live_visitors': 'view_analytics_report',
        'traffic': 'view_analytics_report',
    }

    @extend_schema(
        tags=["Analytics"],
        summary="Record a visitor heartbeat",
        description=(
            "Public endpoint the storefront calls periodically while a "
            "visitor has a tab open, used to estimate live visitor count. "
            "`session_id` is a client-generated, non-persistent identifier "
            "(sessionStorage, not a cookie) -- not tied to any account."
        ),
        request=VisitorHeartbeatSerializer,
        responses={204: None},
    )
    @action(
        detail=False,
        methods=['post'],
        url_path='heartbeat',
        permission_classes=[AllowAny],
    )
    def heartbeat(self, request):
        serializer = VisitorHeartbeatSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        record_heartbeat(serializer.validated_data['session_id'])
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        tags=["Analytics"],
        summary="Live visitor count",
        description=(
            "Count of distinct visitor sessions with a heartbeat in the "
            "last 90 seconds."
        ),
        request=None,
        responses={200: LiveVisitorsSerializer},
    )
    @action(detail=False, methods=['get'], url_path='live-visitors')
    def live_visitors(self, request):
        data = get_live_visitor_count()
        serializer = LiveVisitorsSerializer({'success': True, 'data': data})
        return Response(serializer.data)

    @extend_schema(
        tags=["Analytics"],
        summary="GA4 traffic report",
        description=(
            "Sessions, conversion rate, top traffic channels and top "
            "countries for the period, read from Google Analytics 4 (the "
            "storefront already sends this data to GA4 via GTM). Returns "
            "`data.configured: false` with a `503` status, instead of an "
            "error, when GA4 is not set up for this deployment."
        ),
        parameters=[
            OpenApiParameter(
                name="days",
                type=int,
                required=False,
                description=(
                    "Reporting period length in days. Default 30, "
                    "maximum 365."
                ),
            ),
        ],
        request=None,
        responses={200: TrafficReportSerializer, 503: TrafficReportSerializer},
    )
    @action(detail=False, methods=['get'], url_path='traffic')
    def traffic(self, request):
        query_serializer = TrafficReportQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)

        data = get_traffic_report(query_serializer.validated_data['days'])

        serializer = TrafficReportSerializer({'success': True, 'data': data})
        http_status = (
            status.HTTP_200_OK
            if data['configured']
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        return Response(serializer.data, status=http_status)
