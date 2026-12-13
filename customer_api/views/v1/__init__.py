# customer_api/views/v1/__init__.py
from .customer_profile import (
    CustomerViewSet,
)
from .customer_address import (
    CustomerAddressViewSet,
)
from .sms_preferences import CustomerSmsPreferencesView


__all__ = [
    "CustomerViewSet",
    "CustomerAddressViewSet",
    "CustomerSmsPreferencesView",
]
