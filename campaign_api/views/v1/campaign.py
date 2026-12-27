# campaign_api/views/v1/campaign.py
from django.db.models import Count
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from EcommerceBackend.core.permission import ModelPermissionAccess
from campaign_api.filters import CampaignFilter
from campaign_api.models import Campaign
from campaign_api.serializers import (
    CampaignDetailSerializer, CampaignListSerializer,
    CampaignPreviewSerializer, CampaignPublicDetailSerializer,
    CampaignPublicListSerializer, CampaignPublishRequestSerializer,
    CampaignPublishResultSerializer, CampaignUpdateResultSerializer,
    CampaignWriteSerializer,
)
from campaign_api.services import campaign as campaign_service
from campaign_api.services import publishing
from campaign_api.services.status import live_campaigns
from product_api.services.pricing import campaign_discounted_count_expression


def _detail(campaign, request):
    campaign = _queryset().get(pk=campaign.pk)
    return CampaignDetailSerializer(
        campaign, context={'request': request},
    ).data


def _queryset():
    return Campaign.objects.filter(is_active=True).annotate(
        product_count=Count('campaign_products', distinct=True),
        discounted_count=campaign_discounted_count_expression(),
    ).select_related('cms_page').prefetch_related(
        'banners', 'selections__product', 'selections__category',
        'selections__brand',
    ).order_by('-created_at', '-id')


@extend_schema(tags=['Sales Campaigns'])
class CampaignViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, ModelPermissionAccess]
    custom_permissions = {
        'preview': 'view_campaign',
        'publish': 'publish_campaign',
        'refresh_products': 'publish_campaign',
        'cancel': 'cancel_campaign',
        'clone': 'add_campaign',
    }
    filter_backends = [
        DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter,
    ]
    filterset_class = CampaignFilter
    ordering_fields = ['created_at', 'start_at', 'end_at', 'name']
    lookup_value_regex = r'\d+'
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        return _queryset()

    def get_serializer_class(self):
        if self.action == 'list':
            return CampaignListSerializer
        if self.action in ('create', 'partial_update'):
            return CampaignWriteSerializer
        return CampaignDetailSerializer

    @extend_schema(
        request=CampaignWriteSerializer, responses=CampaignDetailSerializer,
    )
    def create(self, request, *args, **kwargs):
        serializer = CampaignWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        campaign = campaign_service.create_campaign(
            validated_data=serializer.validated_data, user=request.user,
        )
        return Response(
            _detail(campaign, request), status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        request=CampaignWriteSerializer,
        responses=CampaignUpdateResultSerializer,
        description='Products a changed selection could not take because '
                    'they are in an overlapping campaign are returned in '
                    '`left_out`.',
    )
    def partial_update(self, request, *args, **kwargs):
        campaign = self.get_object()
        serializer = CampaignWriteSerializer(
            campaign, data=request.data, partial=True,
        )
        serializer.is_valid(raise_exception=True)
        campaign, left_out = campaign_service.update_campaign(
            campaign=campaign, validated_data=serializer.validated_data,
            user=request.user,
        )
        return Response(dict(_detail(campaign, request), left_out=left_out))

    def destroy(self, request, *args, **kwargs):
        campaign_service.delete_campaign(
            campaign=self.get_object(), user=request.user,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=None, responses=CampaignPreviewSerializer)
    @action(detail=True, methods=['post'], url_path='preview')
    def preview(self, request, pk=None):
        data = publishing.preview(self.get_object())
        return Response(CampaignPreviewSerializer(data).data)

    @extend_schema(
        request=CampaignPublishRequestSerializer,
        responses=CampaignPublishResultSerializer,
        description='Publish a draft. Send `start_now: true` to start at '
                    'the moment of publishing.',
    )
    @action(detail=True, methods=['post'], url_path='publish')
    def publish(self, request, pk=None):
        options = CampaignPublishRequestSerializer(data=request.data)
        options.is_valid(raise_exception=True)
        campaign, outcome = publishing.publish(
            campaign=self.get_object(), user=request.user,
            start_now=options.validated_data['start_now'],
        )
        return Response(
            dict(outcome, campaign=_detail(campaign, request))
        )

    @extend_schema(request=None, responses=CampaignPublishResultSerializer)
    @action(detail=True, methods=['post'], url_path='refresh-products')
    def refresh_products(self, request, pk=None):
        campaign, outcome = publishing.refresh_products(
            campaign=self.get_object(), user=request.user,
        )
        return Response(
            dict(outcome, campaign=_detail(campaign, request))
        )

    @extend_schema(request=None, responses=CampaignDetailSerializer)
    @action(detail=True, methods=['post'], url_path='cancel')
    def cancel(self, request, pk=None):
        campaign = publishing.cancel(
            campaign=self.get_object(), user=request.user,
        )
        return Response(_detail(campaign, request))

    @extend_schema(request=None, responses=CampaignDetailSerializer)
    @action(detail=True, methods=['post'], url_path='clone')
    def clone(self, request, pk=None):
        copy = campaign_service.clone_campaign(
            campaign=self.get_object(), user=request.user,
        )
        return Response(
            _detail(copy, request), status=status.HTTP_201_CREATED,
        )


@extend_schema(tags=['Sales Campaigns'])
class CampaignPublicLiveView(APIView):
    """Live campaigns, for storefront footer and homepage links."""

    permission_classes = [AllowAny]

    @extend_schema(responses=CampaignPublicListSerializer(many=True))
    def get(self, request):
        return Response(
            CampaignPublicListSerializer(live_campaigns(), many=True).data
        )


@extend_schema(tags=['Sales Campaigns'])
class CampaignPublicDetailView(APIView):
    """A live campaign's landing page data; 404 before and after."""

    permission_classes = [AllowAny]

    @extend_schema(responses=CampaignPublicDetailSerializer)
    def get(self, request, slug):
        campaign = get_object_or_404(
            live_campaigns().select_related('cms_page').prefetch_related(
                'banners'),
            slug__iexact=slug,
        )
        return Response(CampaignPublicDetailSerializer(campaign).data)
