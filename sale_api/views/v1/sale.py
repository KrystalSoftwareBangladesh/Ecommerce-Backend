# sale_api/views/v1/sale.py
from django.core.exceptions import ValidationError as DjangoValidationError
from calendar import monthrange
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from django.db.models import Count, Prefetch, Q, Sum
from django.db.models.functions import TruncMonth
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter, OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    extend_schema, extend_schema_view, OpenApiParameter,
)

import django_filters
import logging

from EcommerceBackend.core.months import last_month_starts, monthly_trend
from product_api.services.product_image import thumbnail_images_prefetch
from sale_api.invoice import build_invoice_pdf, get_invoice_filename
from sale_api.packing_slip import (
    build_packing_slip_pdf,
    get_packing_slip_filename,
)
from sale_api.models import (
    Sale, SaleItem, SaleStatus, get_next_sale_statuses,
)
from sale_api.serializers import (
    SalePeriodCountsSerializer,
    SaleMonthlyOrdersSerializer,
    SaleCreateSerializer, SaleUpdateSerializer, SaleListSerializer,
    SaleDetailSerializer, SaleChannelListSerializer, SaleStatusListSerializer,
    SaleStatusUpdateSerializer, SaleCountSummarySerializer,
    SaleAmountSummarySerializer, SalePendingCountSerializer,
    SaleTrackingSerializer,
    SalePerformanceReportQuerySerializer,
    SalePerformanceReportSerializer,
    RecentOrdersSerializer,
    SalesByCategoryQuerySerializer,
    SalesByCategoryReportSerializer,
    SalesByBrandQuerySerializer,
    SalesByBrandReportSerializer,
)
from sale_api.services import (
    create_sale, update_sale, update_sale_status,
    get_recent_orders, get_sales_by_brand, get_sales_by_category,
    mark_cod_payment_collected,
)
from EcommerceBackend.core.permission import (
    CustomPermissionAccessMixin,
    ModelPermissionAccess,
)

logger = logging.getLogger(__name__)


def _growth_percentage(current_value, previous_value):
    if not previous_value:
        return None
    growth = (
        (Decimal(current_value) - Decimal(previous_value))
        / Decimal(previous_value) * 100
    )
    return float(growth.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def _period_count_windows(today):
    """Current and previous date spans for the today/week/month cards.

    Today is compared with the whole of yesterday. A week (Monday start)
    and a month are compared with the same span of the previous week or
    month, so an unfinished period is not set against a finished one. The
    previous month's end is clamped to its last day.
    """
    yesterday = today - timedelta(days=1)
    week_start = today - timedelta(days=today.weekday())
    previous_week_start = week_start - timedelta(days=7)
    month_start = today.replace(day=1)
    previous_month_start = (month_start - timedelta(days=1)).replace(day=1)
    previous_month_days = monthrange(
        previous_month_start.year, previous_month_start.month)[1]
    previous_month_end = previous_month_start.replace(
        day=min(today.day, previous_month_days))
    return {
        'today': (today, today, yesterday, yesterday),
        'week': (
            week_start, today,
            previous_week_start,
            previous_week_start + (today - week_start),
        ),
        'month': (
            month_start, today, previous_month_start, previous_month_end),
    }


class SaleFilter(django_filters.FilterSet):
    start_date = django_filters.DateFilter(
        field_name='sale_date', lookup_expr='gte')
    end_date = django_filters.DateFilter(
        field_name='sale_date', lookup_expr='lte')

    class Meta:
        model = Sale
        fields = ['customer', 'channel', 'status', 'start_date', 'end_date']


@extend_schema_view(
    create=extend_schema(responses={201: SaleDetailSerializer}),
    partial_update=extend_schema(responses={200: SaleDetailSerializer}),
    update_status=extend_schema(
        summary="Update sale status",
        request=SaleStatusUpdateSerializer,
        responses={200: SaleDetailSerializer},
    ),
    channels=extend_schema(
        summary="List available sale channels",
        description="Returns the canonical channel values and labels for sales.",  # noqa: E501
        responses={200: SaleChannelListSerializer}
    ),
    statuses=extend_schema(
        summary="List available sale statuses",
        description="Returns the canonical sale statuses and allowed next-step transitions.",  # noqa: E501
        responses={200: SaleStatusListSerializer}
    )
)
@extend_schema(tags=["Sales"])
class SaleViewSet(CustomPermissionAccessMixin, viewsets.ModelViewSet):
    permission_classes = [ModelPermissionAccess]
    custom_permissions = {
        'mark_cod_paid': 'collect_sale_payment',
    }
    queryset = Sale.objects.none()
    filter_backends = [DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = SaleFilter
    search_fields = ['invoice_number']
    ordering_fields = ['sale_date', 'total_amount', 'id']
    ordering = ['-sale_date', '-id']

    def get_queryset(self):
        qs = Sale.objects.filter(is_active=True)
        if self.action == 'list':
            # The list view only needs the customer's name and an item
            # count, not the nested payment method/account/transaction
            # objects or full item rows the detail view renders
            # (issue #452).
            return qs.select_related('customer__user').annotate(
                item_count=Count('items')
            )
        return qs.select_related(
            'customer__user',
            'payment_method',
            'account',
            'accounting_transaction',
            'return_transaction',
        ).prefetch_related(
            Prefetch(
                'items',
                queryset=SaleItem.objects.select_related(
                    'product_variant__product'
                ).prefetch_related(
                    thumbnail_images_prefetch(
                        'product_variant__product__images'
                    ),
                ),
            )
        )

    def get_serializer_class(self):
        if self.action == 'list':
            return SaleListSerializer
        if self.action == 'retrieve':
            return SaleDetailSerializer
        if self.action == 'create':
            return SaleCreateSerializer
        if self.action in ['update', 'partial_update']:
            return SaleUpdateSerializer
        if self.action == 'update_status':
            return SaleStatusUpdateSerializer
        if self.action == 'track':
            return SaleTrackingSerializer
        return SaleDetailSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            sale = create_sale(
                request.user,
                serializer.validated_data
            )
        except (DjangoValidationError, DRFValidationError):
            logger.warning(
                "Sale creation failed due to validation error.",
                exc_info=True
            )
            return Response({
                'detail': 'Invalid sale data provided.'
            }, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            SaleDetailSerializer(sale).data,
            status=status.HTTP_201_CREATED
        )

    def partial_update(self, request, *args, **kwargs):
        sale = self.get_object()
        serializer = self.get_serializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        validated_data = dict(serializer.validated_data)
        next_status = validated_data.pop('status', None)
        account = validated_data.get('account')
        payment_method = validated_data.get('payment_method')
        try:
            if validated_data:
                sale = update_sale(request.user, sale, validated_data)
            if next_status is not None:
                sale = update_sale_status(
                    request.user,
                    sale,
                    next_status,
                    account=account,
                    payment_method=payment_method,
                )
        except (DjangoValidationError, DRFValidationError):
            return Response({
                'detail': 'Invalid request data.'
            }, status=status.HTTP_400_BAD_REQUEST)
        return Response(SaleDetailSerializer(sale).data)

    def destroy(self, request, *args, **kwargs):
        sale = self.get_object()
        if sale.status != SaleStatus.PENDING:
            return Response({
                'detail': 'Cannot delete sale unless status is pending.'
            }, status=status.HTTP_400_BAD_REQUEST)
        sale.is_active = False
        sale.save()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'], url_path='update-status')
    def update_status(self, request, pk=None):
        sale = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            sale = update_sale_status(
                request.user,
                sale,
                serializer.validated_data['status'],
                account=serializer.validated_data.get('account'),
                payment_method=serializer.validated_data.get('payment_method'),
            )
        except (DjangoValidationError, DRFValidationError):
            return Response({
                'detail': 'Invalid request data.'
            }, status=status.HTTP_400_BAD_REQUEST)
        return Response(SaleDetailSerializer(sale).data)

    @action(
        detail=True,
        methods=['post'],
        url_path='mark-paid',
    )
    def mark_cod_paid(self, request, pk=None):
        sale = self.get_object()
        try:
            sale = mark_cod_payment_collected(
                request.user,
                sale,
            )
        except (DjangoValidationError, DRFValidationError) as exc:  # noqa
            logger.warning(
                'Validation error while marking COD payment as collected.',
                exc_info=True,
            )
            return Response(
                {'detail': 'Unable to mark payment as collected.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response({
            'id': sale.id,
            'status': sale.status,
            'payment_status': sale.payment_status,
            'message': 'Payment collected.',
        })

    @action(detail=False, methods=['get'], url_path='channels')
    def channels(self, request):
        channels = [
            {'value': value, 'label': label}
            for value, label in Sale.SaleChannel.choices
        ]
        return Response({
            'default': Sale.SaleChannel.WALK_IN,
            'channels': channels
        })

    @action(detail=False, methods=['get'], url_path='statuses')
    def statuses(self, request):
        statuses = [
            {'value': value, 'label': label}
            for value, label in SaleStatus.choices
        ]
        transitions = {
            status_value: get_next_sale_statuses(status_value)
            for status_value, _ in SaleStatus.choices
        }
        return Response({
            'default': SaleStatus.PENDING,
            'statuses': statuses,
            'transitions': transitions,
        })

    @extend_schema(
        tags=["Sales"],
        summary="Sale count summary",
        description="Number of sales grouped by status.",
        request=None,
        responses={200: SaleCountSummarySerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='summary',
        pagination_class=None,
    )
    def summary(self, request):
        queryset = self.filter_queryset(self.get_queryset())
        rows = queryset.order_by().values('status').annotate(
            count=Count('id')
        )
        counts = {value: 0 for value, _ in SaleStatus.choices}
        counts.update({row['status']: row['count'] for row in rows})
        serializer = SaleCountSummarySerializer({
            'success': True,
            'data': counts,
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Sales"],
        summary="Sale amount summary",
        description="Sum of total_amount grouped by status.",
        request=None,
        responses={200: SaleAmountSummarySerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='amount-summary',
        pagination_class=None,
    )
    def amount_summary(self, request):
        queryset = self.filter_queryset(self.get_queryset())
        rows = queryset.order_by().values('status').annotate(
            total=Sum('total_amount')
        )
        amounts = {
            value: Decimal('0.00') for value, _ in SaleStatus.choices
        }
        amounts.update({
            row['status']: row['total'] for row in rows
            if row['total'] is not None
        })
        serializer = SaleAmountSummarySerializer({
            'success': True,
            'data': amounts,
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Sales"],
        summary="Sale pending count",
        description=(
            "Count of active sales currently in PENDING status."
        ),
        request=None,
        responses={200: SalePendingCountSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='pending-count',
        pagination_class=None,
    )
    def pending_count(self, request):
        count = Sale.objects.filter(
            is_active=True,
            status=SaleStatus.PENDING,
        ).aggregate(pending_orders=Count('id'))['pending_orders']
        serializer = SalePendingCountSerializer({
            'success': True,
            'data': {'pending_orders': count},
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Sales"],
        summary="Sales performance report",
        description=(
            "Order and revenue totals for a reporting period ending "
            "today, compared against the immediately preceding period "
            "of equal duration, the period's total delivered-order "
            "amount, plus a zero-filled daily trend, today's order "
            "count and the latest order's details."
        ),
        parameters=[
            OpenApiParameter(
                name="days",
                type=int,
                required=False,
                description=(
                    "Reporting period length in days. Default 90, "
                    "maximum 365."
                ),
            ),
            OpenApiParameter(
                name="channel",
                type=str,
                required=False,
                enum=[value for value, _ in Sale.SaleChannel.choices],
            ),
            OpenApiParameter(
                name="customer",
                type=int,
                required=False,
                description="Customer ID.",
            ),
            OpenApiParameter(
                name="status",
                type=str,
                required=False,
                enum=[value for value, _ in SaleStatus.choices],
            ),
        ],
        request=None,
        responses={200: SalePerformanceReportSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='reports/performance',
        filter_backends=[],
        pagination_class=None,
    )
    def performance_report(self, request):
        query_serializer = SalePerformanceReportQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)
        days = query_serializer.validated_data['days']

        base_queryset = Sale.objects.filter(is_active=True)
        sale_filter = SaleFilter(
            data={
                key: value
                for key in ('channel', 'customer', 'status')
                if (value := request.query_params.get(key))
            },
            queryset=base_queryset,
            request=request,
        )
        if not sale_filter.is_valid():
            raise DRFValidationError(sale_filter.errors)
        filtered_queryset = sale_filter.qs

        end_date = timezone.now().date()
        start_date = end_date - timedelta(days=days - 1)
        previous_end_date = start_date - timedelta(days=1)
        previous_start_date = previous_end_date - timedelta(days=days - 1)

        current_qs = filtered_queryset.filter(
            sale_date__gte=start_date, sale_date__lte=end_date
        )
        previous_qs = filtered_queryset.filter(
            sale_date__gte=previous_start_date,
            sale_date__lte=previous_end_date,
        )

        current_totals = current_qs.aggregate(
            total_orders=Count('id'),
            total_revenue=Sum('total_amount'),
            delivered_order_amount=Sum(
                'total_amount',
                filter=Q(status=SaleStatus.DELIVERED),
            ),
        )
        previous_totals = previous_qs.aggregate(
            total_orders=Count('id'), total_revenue=Sum('total_amount')
        )

        total_orders = current_totals['total_orders'] or 0
        total_revenue = (
            current_totals['total_revenue'] or Decimal('0.00')
        )
        delivered_order_amount = (
            current_totals['delivered_order_amount'] or Decimal('0.00')
        )
        average_order_value = (
            (total_revenue / total_orders).quantize(
                Decimal('0.01'), rounding=ROUND_HALF_UP
            )
            if total_orders else Decimal('0.00')
        )

        previous_period_orders = previous_totals['total_orders'] or 0
        previous_period_revenue = (
            previous_totals['total_revenue'] or Decimal('0.00')
        )

        daily_rows = current_qs.order_by().values('sale_date').annotate(
            order_count=Count('id'), revenue=Sum('total_amount')
        )
        daily_map = {row['sale_date']: row for row in daily_rows}
        daily_trend = []
        cursor = start_date
        while cursor <= end_date:
            row = daily_map.get(cursor)
            daily_trend.append({
                'date': cursor,
                'order_count': row['order_count'] if row else 0,
                'revenue': row['revenue'] if row else Decimal('0.00'),
            })
            cursor += timedelta(days=1)

        today_orders = filtered_queryset.filter(
            sale_date=end_date
        ).count()
        last_sale = (
            filtered_queryset.select_related('customer__user')
            .order_by('-sale_date', '-id')
            .first()
        )
        last_order = None
        if last_sale is not None:
            last_order = {
                'id': last_sale.id,
                'customer_name': last_sale.customer.user.full_name,
                'customer_email': last_sale.customer.user.email,
                'sale_date': last_sale.sale_date,
                'created_at': last_sale.created_at,
                'total_amount': last_sale.total_amount,
            }

        serializer = SalePerformanceReportSerializer({
            'success': True,
            'data': {
                'period': {
                    'days': days,
                    'start_date': start_date,
                    'end_date': end_date,
                },
                'overview': {
                    'total_orders': total_orders,
                    'total_revenue': total_revenue,
                    'average_order_value': average_order_value,
                    'delivered_order_amount': delivered_order_amount,
                },
                'comparison': {
                    'previous_period_orders': previous_period_orders,
                    'order_growth_percentage': _growth_percentage(
                        total_orders, previous_period_orders
                    ),
                    'previous_period_revenue': previous_period_revenue,
                    'revenue_growth_percentage': _growth_percentage(
                        total_revenue, previous_period_revenue
                    ),
                },
                'daily_trend': daily_trend,
                'today_orders': today_orders,
                'last_order': last_order,
            },
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Sales"],
        summary="Order counts for today, this week and this month",
        description=(
            "Active orders (not cancelled or returned) for today, this "
            "week (Monday start) and this month, each with the comparable "
            "previous period (yesterday, the same span of last week, the "
            "same span of last month) and the growth percentage."
        ),
        request=None,
        responses={200: SalePeriodCountsSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='reports/period-counts',
        filter_backends=[],
        pagination_class=None,
    )
    def period_counts_report(self, request):
        windows = _period_count_windows(timezone.now().date())
        counted = Sale.objects.filter(is_active=True).exclude(
            status__in=[SaleStatus.CANCELLED, SaleStatus.RETURNED])
        counts = counted.aggregate(**{
            f'{name}_{side}': Count('id', filter=Q(
                sale_date__gte=start, sale_date__lte=end))
            for name, (cs, ce, ps, pe) in windows.items()
            for side, start, end in (
                ('current', cs, ce), ('previous', ps, pe))
        })
        data = {}
        for name, (cs, ce, ps, pe) in windows.items():
            current = counts[f'{name}_current']
            previous = counts[f'{name}_previous']
            data[name] = {
                'current': current,
                'previous': previous,
                'growth_percentage': _growth_percentage(current, previous),
                'start_date': cs,
                'end_date': ce,
                'previous_start_date': ps,
                'previous_end_date': pe,
            }
        return Response(
            SalePeriodCountsSerializer({'success': True, 'data': data}).data)

    @extend_schema(
        tags=["Sales"],
        summary="Orders per month",
        description=(
            "Active orders (not cancelled or returned) per calendar "
            "month for the last 12 months including the current "
            "(unfinished) month, zero-filled, oldest first."
        ),
        request=None,
        responses={200: SaleMonthlyOrdersSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='reports/monthly-orders',
        filter_backends=[],
        pagination_class=None,
    )
    def monthly_orders_report(self, request):
        today = timezone.now().date()
        months = last_month_starts(today)
        rows = (
            Sale.objects.filter(
                is_active=True,
                sale_date__gte=months[0],
                sale_date__lte=today,
            )
            .exclude(status__in=[SaleStatus.CANCELLED, SaleStatus.RETURNED])
            .annotate(month=TruncMonth('sale_date'))
            .order_by()
            .values('month')
            .annotate(count=Count('id'))
        )
        counts = {
            (row['month'].year, row['month'].month): row['count']
            for row in rows
        }
        return Response(SaleMonthlyOrdersSerializer({
            'success': True,
            'data': {
                'period': {
                    'months': len(months),
                    'start_date': months[0],
                    'end_date': today,
                },
                'monthly_trend': monthly_trend(months, counts),
            },
        }).data)

    @extend_schema(
        tags=["Sales"],
        summary="Recent orders",
        description="Returns the 5 most recently placed active sales.",
        request=None,
        responses={200: RecentOrdersSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='recent',
        filter_backends=[],
        pagination_class=None,
    )
    def recent(self, request):
        data = get_recent_orders()

        serializer = RecentOrdersSerializer({
            'success': True,
            'data': data,
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Sales"],
        summary="Sales by product category",
        description=(
            "Sales amount grouped by top-level product category "
            "for a reporting period ending today. CANCELLED and "
            "RETURNED sales are excluded. A product in several "
            "categories is counted in each of them; products "
            "without a category are reported as \"Uncategorized\". "
            "Each row also reports its sold unit count."
        ),
        parameters=[
            OpenApiParameter(
                name="days",
                type=int,
                required=False,
                description=(
                    "Reporting period length in days. "
                    "Default 90, maximum 365."
                ),
            ),
        ],
        request=None,
        responses={200: SalesByCategoryReportSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='reports/by-category',
        filter_backends=[],
        pagination_class=None,
    )
    def sales_by_category(self, request):
        query_serializer = SalesByCategoryQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)
        data = get_sales_by_category(
            **query_serializer.validated_data
        )
        serializer = SalesByCategoryReportSerializer({
            'success': True,
            'data': data,
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Sales"],
        summary="Sales by product brand",
        description=(
            "Sales amount grouped by product brand for a "
            "reporting period ending today. CANCELLED and "
            "RETURNED sales are excluded. A product belongs to "
            "one brand; products without a brand are reported "
            "as \"Unbranded\". Each row also reports its sold "
            "unit count."
        ),
        parameters=[
            OpenApiParameter(
                name="days",
                type=int,
                required=False,
                description=(
                    "Reporting period length in days. "
                    "Default 90, maximum 365."
                ),
            ),
        ],
        request=None,
        responses={200: SalesByBrandReportSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='reports/by-brand',
        filter_backends=[],
        pagination_class=None,
    )
    def sales_by_brand(self, request):
        query_serializer = SalesByBrandQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)
        data = get_sales_by_brand(
            **query_serializer.validated_data
        )
        serializer = SalesByBrandReportSerializer({
            'success': True,
            'data': data,
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Sales"],
        summary="Download the invoice PDF of an order",
        description=(
            "Returns the invoice, or the order summary for a pending or "
            "cancelled order, as a PDF attachment. Requires "
            "`sale_api.view_sale`."
        ),
        request=None,
        responses={(200, 'application/pdf'): OpenApiTypes.BINARY},
    )
    @action(
        detail=True,
        methods=['get'],
        url_path='invoice',
        filter_backends=[],
        pagination_class=None,
    )
    def invoice(self, request, pk=None):
        sale = self.get_object()
        response = HttpResponse(
            build_invoice_pdf(sale), content_type='application/pdf',
        )
        response['Content-Disposition'] = (
            f'attachment; filename="{get_invoice_filename(sale)}"'
        )
        return response

    @extend_schema(
        tags=["Sales"],
        summary="Download the packing slip PDF of an order",
        description=(
            "Staff only; requires `sale_api.view_sale`. Lists the items, "
            "ship-to details and, for an unpaid Cash on Delivery order, "
            "the cash to collect. It never prints prices, notes, billing "
            "or accounting data."
        ),
        request=None,
        responses={(200, 'application/pdf'): OpenApiTypes.BINARY},
    )
    @action(
        detail=True,
        methods=['get'],
        url_path='packing-slip',
        filter_backends=[],
        pagination_class=None,
    )
    def packing_slip(self, request, pk=None):
        sale = self.get_object()
        response = HttpResponse(
            build_packing_slip_pdf(sale), content_type='application/pdf',
        )
        response['Content-Disposition'] = (
            f'attachment; filename="{get_packing_slip_filename(sale)}"'
        )
        return response

    @extend_schema(
        tags=["Sales"],
        summary="Track order by invoice number",
        description=(
            "Public endpoint. Returns the order details and fulfilment "
            "status for the given invoice number. Customer identity, "
            "contact details, notes and payment information are never "
            "included. Unknown or inactive invoices return 404."
        ),
        request=None,
        responses={200: SaleTrackingSerializer},
    )
    @action(
        detail=False,
        methods=['get'],
        url_path='track/(?P<invoice_number>[^/]+)',
        permission_classes=[AllowAny],
        pagination_class=None,
    )
    def track(self, request, invoice_number=None):
        sale = get_object_or_404(
            self.get_queryset().prefetch_related(
                'items__product_variant__product'
            ),
            invoice_number=invoice_number,
        )
        serializer = self.get_serializer(sale)
        return Response(serializer.data)
