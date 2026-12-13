# customer_api/urls/v1.py
from django.urls import path
from rest_framework.routers import DefaultRouter
from customer_api.views import v1

router = DefaultRouter()
router.register(r"customers", v1.CustomerViewSet, basename="customer")
router.register(
    r"customer-addresses",
    v1.CustomerAddressViewSet,
    basename="customer-address",
)

urlpatterns = [
    # Before the router: `customers/me/...` must not read "me" as an id.
    path(
        "customers/me/sms-preferences/",
        v1.CustomerSmsPreferencesView.as_view(),
        name="customer-sms-preferences",
    ),
] + router.urls
