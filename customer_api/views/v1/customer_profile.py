from datetime import timedelta

from django.db.models import Count
from django.db.models.functions import TruncDate
from django.utils import timezone

from rest_framework import viewsets, filters
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend

from drf_spectacular.utils import extend_schema, OpenApiParameter

from EcommerceBackend.core.permission import ModelPermissionAccess

from customer_api.filters import CustomerFilter
from customer_api.models import CustomerProfile
from customer_api.services import (
    change_customer_phone,
    convert_customer_to_staff,
    list_addresses,
    get_customer_cart,
    get_customer_overview,
    get_customer_summary,
    get_customer_verification,
    list_customer_wishlist,
)
from customer_api.serializers import (
    CustomerProfileCreateSerializer,
    CustomerProfileUpdateSerializer,
    CustomerProfileSelfUpdateSerializer,
    CustomerProfileListSerializer,
    CustomerProfileDetailSerializer,
    CustomerSignupReportQuerySerializer,
    CustomerSignupReportSerializer,
    CustomerSummarySerializer,
    CustomerOverviewSerializer,
    CustomerVerificationSerializer,
    CustomerCartSerializer,
    CustomerWishlistItemSerializer,
    CustomerAddressListSerializer,
    CustomerPhoneChangeSerializer,
)


class CustomerProfilePermission(ModelPermissionAccess):
    """
    Staff need the Django model permission of the action (view / add /
    change / delete `customerprofile`). A customer may also view and edit
    their own profile, and nothing else.
    """

    OWN_PROFILE_PERMS = {
        "retrieve": "customer_api.view_customerprofile",
        "update": "customer_api.change_customerprofile",
        "partial_update": "customer_api.change_customerprofile",
    }

    def has_permission(self, request, view):
        if view.action in self.OWN_PROFILE_PERMS:
            # Decided per object: staff permission or own profile.
            return bool(request.user and request.user.is_authenticated)
        return super().has_permission(request, view)

    def has_object_permission(self, request, view, obj):
        permission = self.OWN_PROFILE_PERMS.get(view.action)
        if permission is None:
            return True
        return (
            obj.user_id == request.user.id
            or request.user.has_perm(permission)
        )


class CustomerDataPermission(IsAuthenticated):
    """
    Staff views of one customer's data: the customer view permission
    plus the view permission of the data shown.
    """

    required_perms = ("customer_api.view_customerprofile",)

    def has_permission(self, request, view):
        return super().has_permission(request, view) and (
            request.user.has_perms(self.required_perms)
        )


class CustomerConvertToStaffPermission(CustomerDataPermission):
    """Turning a customer into staff has its own permission."""

    required_perms = ("customer_api.convert_customer_to_staff",)


class CustomerPhoneChangePermission(CustomerDataPermission):
    """The phone is also a login credential: it has its own permission."""

    required_perms = (
        "customer_api.view_customerprofile",
        "customer_api.change_customer_phone",
    )


class CustomerSummaryPermission(CustomerDataPermission):
    """The summary reveals order figures."""

    required_perms = (
        "customer_api.view_customerprofile",
        "sale_api.view_sale",
    )


class CustomerCartPermission(CustomerDataPermission):
    required_perms = (
        "customer_api.view_customerprofile",
        "cart_api.view_cart",
    )


class CustomerWishlistPermission(CustomerDataPermission):
    required_perms = (
        "customer_api.view_customerprofile",
        "wishlist_api.view_wishlist",
    )


class CustomerAddressesPermission(CustomerDataPermission):
    required_perms = (
        "customer_api.view_customerprofile",
        "customer_api.view_customeraddress",
    )


@extend_schema(tags=["Customers"])
class CustomerViewSet(viewsets.ModelViewSet):
    queryset = CustomerProfile.objects.select_related("user").all()
    permission_classes = [CustomerProfilePermission]
    filter_backends = [DjangoFilterBackend,
                       filters.SearchFilter, filters.OrderingFilter]
    filterset_class = CustomerFilter
    search_fields = [
        "user__first_name", "user__middle_name", "user__last_name",
        "user__email", "user__phone", "facebook_profile_url",
    ]
    ordering_fields = [
        "created_at", "user__date_joined", "user__first_name", "id"]
    ordering = ["-user__date_joined", "-id"]

    def get_queryset(self):
        qs = super().get_queryset()
        # Customers see only their own profile
        # if not self.request.user.is_superuser:
        #     qs = qs.filter(user=self.request.user)
        return qs

    def get_serializer_class(self):
        if self.action == "create":
            return CustomerProfileCreateSerializer
        if self.action in ["update", "partial_update"]:
            # Without the staff permission this is a customer editing
            # their own profile (the object permission allows only that).
            if getattr(self, "swagger_fake_view", False) or (
                self.request.user.has_perm(
                    "customer_api.change_customerprofile"
                )
            ):
                return CustomerProfileUpdateSerializer
            return CustomerProfileSelfUpdateSerializer
        if self.action == "list":
            return CustomerProfileListSerializer
        return CustomerProfileDetailSerializer

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save()

    @extend_schema(
        tags=["Customers"],
        summary="Convert a customer into staff",
        description=(
            "Changes the account's role from CUSTOMER to STAFF. The "
            "customer profile, orders, cart and addresses are kept, no "
            "role (group) is assigned, and it cannot be undone here. "
            "Refused for an account that is already staff or owner, or "
            "inactive. Requires `customer_api.convert_customer_to_staff`."
        ),
        request=None,
        responses={200: CustomerProfileDetailSerializer},
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="convert-to-staff",
        permission_classes=[CustomerConvertToStaffPermission],
        filter_backends=[],
        pagination_class=None,
    )
    def convert_to_staff(self, request, pk=None):
        customer = convert_customer_to_staff(self.get_object())
        return Response(CustomerProfileDetailSerializer(customer).data)

    @extend_schema(
        tags=["Customers"],
        summary="Customers overview",
        description=(
            "Figures for the admin customers page, over the active "
            "customer profiles: the total and new in the last 7 and 30 "
            "days; total orders that are not cancelled or returned; "
            "ordering customers (at least one such order) and the "
            "conversion rate; repeat "
            "customers (two or more such orders) and the repeat rate out "
            "of the ordering customers; customers with a valid phone "
            "(`User.phone`), a valid email, or either (reachable). A rate "
            "is null when it has nothing to divide by. Requires "
            "`customer_api.view_customerprofile` and `sale_api.view_sale`."
        ),
        request=None,
        responses={200: CustomerOverviewSerializer},
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="reports/overview",
        filter_backends=[],
        pagination_class=None,
        permission_classes=[CustomerSummaryPermission],
    )
    def overview(self, request):
        return Response(CustomerOverviewSerializer(
            get_customer_overview()).data)

    @extend_schema(
        tags=["Customers"],
        summary="Change a customer's phone",
        description=(
            "Sets the customer account's phone (`User.phone`), which is "
            "what the customer list and detail show and a login "
            "credential. Nothing else changes, including "
            "`CustomerProfile.phone`. The number must be in the stored "
            "form and belong to no other user; it can be replaced but "
            "not cleared. Refused for a staff or owner account. The new "
            "phone starts unverified. Requires "
            "`customer_api.view_customerprofile` and "
            "`customer_api.change_customer_phone`."
        ),
        request=CustomerPhoneChangeSerializer,
        responses={200: CustomerProfileDetailSerializer},
    )
    @action(
        detail=True,
        methods=["patch"],
        url_path="phone",
        permission_classes=[CustomerPhoneChangePermission],
        filter_backends=[],
        pagination_class=None,
    )
    def phone(self, request, pk=None):
        serializer = CustomerPhoneChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        customer = change_customer_phone(
            self.get_object(), serializer.validated_data["phone"])
        return Response(CustomerProfileDetailSerializer(customer).data)

    @extend_schema(
        tags=["Customers"],
        summary="New customer signups report",
        description=(
            "Day-by-day count of customers created within a reporting "
            "period ending today, zero-filled for days with no "
            "signups. Soft-deleted (`is_active=False`) profiles are "
            "excluded. Requires `customer_api.view_customerprofile`."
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
        ],
        request=None,
        responses={200: CustomerSignupReportSerializer},
    )
    @action(
        detail=False,
        methods=["get"],
        url_path="reports/new-customers",
        filter_backends=[],
        pagination_class=None,
    )
    def new_customers_report(self, request):
        query_serializer = CustomerSignupReportQuerySerializer(
            data=request.query_params
        )
        query_serializer.is_valid(raise_exception=True)
        days = query_serializer.validated_data["days"]

        end_date = timezone.now().date()
        start_date = end_date - timedelta(days=days - 1)

        daily_rows = (
            CustomerProfile.objects.filter(
                is_active=True,
                user__date_joined__date__gte=start_date,
                user__date_joined__date__lte=end_date,
            )
            .annotate(day=TruncDate("user__date_joined"))
            .order_by()
            .values("day")
            .annotate(count=Count("id"))
        )
        daily_map = {row["day"]: row["count"] for row in daily_rows}
        daily_trend = []
        cursor = start_date
        while cursor <= end_date:
            daily_trend.append({
                "date": cursor,
                "count": daily_map.get(cursor, 0),
            })
            cursor += timedelta(days=1)

        serializer = CustomerSignupReportSerializer({
            "success": True,
            "data": {
                "period": {
                    "days": days,
                    "start_date": start_date,
                    "end_date": end_date,
                },
                "daily_trend": daily_trend,
            },
        })
        return Response(serializer.data)

    @extend_schema(
        tags=["Customers"],
        summary="Customer order summary",
        description=(
            "Order figures for one customer, from their active orders on "
            "every channel: net LTV and average order value from "
            "DELIVERED orders, return rate as RETURNED out of DELIVERED "
            "+ RETURNED (null when both are zero), the total and "
            "cancelled order counts, and the most recent order of any "
            "status. Requires `customer_api.view_customerprofile` and "
            "`sale_api.view_sale`."
        ),
        request=None,
        responses={200: CustomerSummarySerializer},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="summary",
        filter_backends=[],
        pagination_class=None,
        permission_classes=[CustomerSummaryPermission],
    )
    def summary(self, request, pk=None):
        customer = self.get_object()
        serializer = CustomerSummarySerializer(
            get_customer_summary(customer)
        )
        return Response(serializer.data)

    @extend_schema(
        tags=["Customers"],
        summary="Customer's email and phone verification",
        description=(
            "Whether the customer's email and phone are verified, from "
            "one database query. Requires "
            "`customer_api.view_customerprofile`."
        ),
        request=None,
        responses={200: CustomerVerificationSerializer},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="verification",
        filter_backends=[],
        pagination_class=None,
        permission_classes=[CustomerDataPermission],
    )
    def verification(self, request, pk=None):
        return Response(
            CustomerVerificationSerializer(
                get_customer_verification(pk)
            ).data
        )

    @extend_schema(
        tags=["Customers"],
        summary="Customer's current cart",
        description=(
            "The customer's active cart, read-only: each item with a slim "
            "product, quantity and line total (current price x quantity), "
            "plus the total quantity and subtotal. Without an active cart "
            "`id` is null and `items` empty; viewing never creates a "
            "cart. Requires `customer_api.view_customerprofile` and "
            "`cart_api.view_cart`."
        ),
        request=None,
        responses={200: CustomerCartSerializer},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="cart",
        filter_backends=[],
        pagination_class=None,
        permission_classes=[CustomerCartPermission],
    )
    def cart(self, request, pk=None):
        customer = self.get_object()
        serializer = CustomerCartSerializer(
            get_customer_cart(customer),
            context=self.get_serializer_context(),
        )
        return Response(serializer.data)

    @extend_schema(
        tags=["Customers"],
        summary="Customer's wishlist",
        description=(
            "The customer's active wishlist items, newest first, "
            "paginated, each with a slim product. Requires "
            "`customer_api.view_customerprofile` and "
            "`wishlist_api.view_wishlist`."
        ),
        request=None,
        responses={200: CustomerWishlistItemSerializer(many=True)},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="wishlist",
        filter_backends=[],
        permission_classes=[CustomerWishlistPermission],
    )
    def wishlist(self, request, pk=None):
        customer = self.get_object()
        page = self.paginate_queryset(list_customer_wishlist(customer))
        serializer = CustomerWishlistItemSerializer(
            page, many=True, context=self.get_serializer_context()
        )
        return self.get_paginated_response(serializer.data)

    @extend_schema(
        tags=["Customers"],
        summary="Customer's addresses",
        description=(
            "The customer's active saved addresses, shipping and billing, "
            "newest first, read-only. Requires "
            "`customer_api.view_customerprofile` and "
            "`customer_api.view_customeraddress`."
        ),
        request=None,
        responses={200: CustomerAddressListSerializer(many=True)},
    )
    @action(
        detail=True,
        methods=["get"],
        url_path="addresses",
        filter_backends=[],
        pagination_class=None,
        permission_classes=[CustomerAddressesPermission],
    )
    def addresses(self, request, pk=None):
        customer = self.get_object()
        serializer = CustomerAddressListSerializer(
            list_addresses(customer_profile=customer).order_by(
                "-created_at", "-id"),
            many=True,
        )
        return Response(serializer.data)
