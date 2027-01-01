# customer_api/serializers/__init__.py
from .customer_profile import (
    CustomerProfileCreateSerializer,
    CustomerProfileDetailSerializer,
    CustomerProfileListSerializer,
    CustomerProfileUpdateSerializer,
    CustomerProfileSelfUpdateSerializer,
    CustomerSmsPreferencesSerializer,
    CustomerPhoneChangeSerializer,
    CustomerSignupReportQuerySerializer,
    CustomerSignupReportSerializer,
    CustomerMonthlySignupReportSerializer,
)
from .customer_activity import (  # noqa: F401
    CustomerCartSerializer,
    CustomerWishlistItemSerializer,
)
from .customer_summary import (  # noqa: F401
    CustomerSummarySerializer,
    CustomerOverviewSerializer,
    CustomerVerificationSerializer,
)
from .customer_address import (
    CustomerAddressListSerializer,
    CustomerAddressDetailSerializer,
    CustomerAddressCreateUpdateSerializer,
)


__all__ = [
    "CustomerProfileCreateSerializer",
    "CustomerProfileDetailSerializer",
    "CustomerProfileListSerializer",
    "CustomerProfileUpdateSerializer",
    "CustomerProfileSelfUpdateSerializer",
    "CustomerSmsPreferencesSerializer",
    "CustomerPhoneChangeSerializer",
    "CustomerSignupReportQuerySerializer",
    "CustomerSignupReportSerializer",
    "CustomerMonthlySignupReportSerializer",
    "CustomerAddressListSerializer",
    "CustomerAddressDetailSerializer",
    "CustomerAddressCreateUpdateSerializer",
]
