# customer_api/views/v1/sms_preferences.py
from drf_spectacular.utils import extend_schema

from rest_framework import generics
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated

from customer_api import services
from customer_api.serializers import CustomerSmsPreferencesSerializer


@extend_schema(tags=["Customers"])
class CustomerSmsPreferencesView(generics.RetrieveUpdateAPIView):
    """
    The signed-in customer's promotional SMS preference (issue #702). Own
    profile only, so no profile id is needed. Transactional SMS (codes,
    welcome, orders) are never affected.
    """

    permission_classes = [IsAuthenticated]
    serializer_class = CustomerSmsPreferencesSerializer
    http_method_names = ["get", "patch", "options"]

    def get_object(self):
        profile = services.get_customer_profile(self.request.user)
        if profile is None or not profile.is_active:
            raise NotFound("No customer profile for this account.")
        return profile
