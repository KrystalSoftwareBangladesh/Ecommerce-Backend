from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework import status

from user_api.models import User
from customer_api.models import CustomerProfile, CustomerAddress
from shipping_api.models import ShippingZone


class CustomerAddressAPITestCase(TestCase):
    """Test cases for customer address API."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="addrtest@example.com",
            email="addrtest@example.com",
            first_name="Addr",
            last_name="Test",
            password="TestPass123!",
        )
        self.profile = CustomerProfile.objects.create(
            user=self.user, customer_type="WEBSITE"
        )
        self.client.force_authenticate(user=self.user)
        self.list_url = "/api/v1/customer-addresses/"

    def _create_address(self, **overrides):
        data = {
            "address_type": "BILLING",
            "first_name": "John",
            "last_name": "Doe",
            "address_1": "123 Main St",
            "city": "Dhaka",
            "state": "Dhaka",
            "postcode": "1205",
            "country": "BD",
            "phone": "+8801700000000",
        }
        data.update(overrides)
        return self.client.post(
            self.list_url, data, format="json"
        )

    # --- List ---

    def test_list_addresses(self):
        """GET /api/v1/customer-addresses/ returns the user's addresses."""
        self._create_address()
        resp = self.client.get(self.list_url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 1)

    def test_list_excludes_other_users(self):
        """Only the authenticated user's addresses are returned."""
        other = User.objects.create_user(
            username="other@example.com",
            email="other@example.com",
            password="TestPass123!",
        )
        other_profile = CustomerProfile.objects.create(
            user=other, customer_type="WEBSITE"
        )
        CustomerAddress.objects.create(
            customer=other_profile,
            address_type="BILLING",
            first_name="Other",
        )
        self._create_address()
        resp = self.client.get(self.list_url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(
            resp.data["results"][0]["first_name"], "John"
        )

    # --- Create ---

    def test_create_billing_address(self):
        """POST creates a new billing address."""
        resp = self._create_address()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            resp.data["address_type"], "BILLING"
        )
        self.assertEqual(
            CustomerAddress.objects.filter(
                customer=self.profile
            ).count(),
            1,
        )

    def test_create_shipping_address(self):
        """POST creates a new shipping address."""
        resp = self._create_address(address_type="SHIPPING")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            resp.data["address_type"], "SHIPPING"
        )

    def test_create_address_with_shipping_zone(self):
        """A shipping address can carry its delivery zone."""
        zone = ShippingZone.objects.create(
            name="Inside Dhaka", code="inside-dhaka"
        )
        resp = self._create_address(
            address_type="SHIPPING", shipping_zone=zone.id
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["shipping_zone"], zone.id)
        self.assertEqual(
            resp.data["shipping_zone_name"], "Inside Dhaka"
        )
        self.assertEqual(
            resp.data["shipping_zone_code"], "inside-dhaka"
        )

    def test_create_address_without_zone_defaults_null(self):
        resp = self._create_address(address_type="SHIPPING")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(resp.data["shipping_zone"])
        self.assertIsNone(resp.data["shipping_zone_name"])

    def test_create_address_rejects_inactive_zone(self):
        zone = ShippingZone.objects.create(
            name="Old", code="old", is_active=False
        )
        resp = self._create_address(
            address_type="SHIPPING", shipping_zone=zone.id
        )
        self.assertEqual(
            resp.status_code, status.HTTP_400_BAD_REQUEST
        )

    def test_partial_update_sets_zone(self):
        """Tagging a legacy address with a zone via PATCH."""
        zone = ShippingZone.objects.create(
            name="Outside Dhaka", code="outside-dhaka"
        )
        created = self._create_address(address_type="SHIPPING")
        addr_id = created.data["id"]
        resp = self.client.patch(
            f"{self.list_url}{addr_id}/",
            {"shipping_zone": zone.id},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["shipping_zone"], zone.id)
        list_resp = self.client.get(self.list_url)
        results = list_resp.data.get("results", list_resp.data)
        self.assertEqual(
            results[0]["shipping_zone_name"], "Outside Dhaka"
        )

    def test_create_two_shipping_addresses(self):
        """Multiple active shipping addresses are allowed."""
        self._create_address(address_type="SHIPPING")
        resp = self._create_address(
            address_type="SHIPPING",
            first_name="Second",
            address_1="456 Other St",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            CustomerAddress.objects.filter(
                customer=self.profile,
                address_type="SHIPPING",
                is_active=True,
            ).count(),
            2,
        )

    def test_create_requires_authentication(self):
        """Unauthenticated request is rejected."""
        self.client.force_authenticate(user=None)
        resp = self.client.post(
            self.list_url,
            {"address_type": "BILLING"},
            format="json",
        )
        self.assertEqual(
            resp.status_code, status.HTTP_401_UNAUTHORIZED
        )

    # --- Retrieve ---

    def test_retrieve_address(self):
        """GET /api/v1/customer-addresses/{id}/ returns detail."""
        create_resp = self._create_address()
        addr_id = create_resp.data["id"]
        resp = self.client.get(f"{self.list_url}{addr_id}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["id"], addr_id)
        self.assertIn("address_1", resp.data)

    def test_retrieve_other_user_address_404(self):
        """Cannot retrieve another user's address."""
        other = User.objects.create_user(
            username="other2@example.com",
            email="other2@example.com",
            password="TestPass123!",
        )
        other_profile = CustomerProfile.objects.create(
            user=other, customer_type="WEBSITE"
        )
        addr = CustomerAddress.objects.create(
            customer=other_profile,
            address_type="BILLING",
            first_name="Other",
        )
        resp = self.client.get(f"{self.list_url}{addr.id}/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    # --- Update (PATCH) ---

    def test_partial_update_address(self):
        """PATCH updates specified fields."""
        create_resp = self._create_address()
        addr_id = create_resp.data["id"]
        resp = self.client.patch(
            f"{self.list_url}{addr_id}/",
            {"city": "Chittagong"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["city"], "Chittagong")

    # --- Delete (soft) ---

    def test_delete_address(self):
        """DELETE soft-deletes the address."""
        create_resp = self._create_address()
        addr_id = create_resp.data["id"]
        resp = self.client.delete(f"{self.list_url}{addr_id}/")
        self.assertEqual(
            resp.status_code, status.HTTP_204_NO_CONTENT
        )
        addr = CustomerAddress.objects.get(id=addr_id)
        self.assertFalse(addr.is_active)
        self.assertIsNotNone(addr.deleted_at)

    def test_deleted_address_not_in_list(self):
        """Soft-deleted addresses are excluded from list."""
        create_resp = self._create_address()
        addr_id = create_resp.data["id"]
        self.client.delete(f"{self.list_url}{addr_id}/")
        resp = self.client.get(self.list_url)
        self.assertEqual(len(resp.data["results"]), 0)


class ShippingAddressPhoneTestCase(CustomerAddressAPITestCase):
    """A shipping address needs a valid phone (issue #630)."""

    def test_shipping_address_requires_phone(self):
        resp = self._create_address(address_type="SHIPPING", phone="")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("phone", resp.data["errors"])

    def test_billing_address_requires_phone(self):
        resp = self._create_address(address_type="BILLING", phone="")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        resp = self.client.post(self.list_url, {
            "address_type": "BILLING", "first_name": "John",
            "address_1": "123 Main St", "city": "Dhaka", "country": "BD",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_separators_only_phone_is_refused(self):
        resp = self._create_address(address_type="SHIPPING", phone=" - () ")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_phone_is_rejected(self):
        resp = self._create_address(address_type="SHIPPING", phone="abc")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_phone_is_stored_normalised(self):
        resp = self._create_address(
            address_type="SHIPPING", phone="+880 1711-000 000")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["phone"], "+8801711000000")

    def test_patch_cannot_clear_a_shipping_phone(self):
        addr_id = self._create_address(address_type="SHIPPING").data["id"]
        resp = self.client.patch(
            f"{self.list_url}{addr_id}/", {"phone": ""}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_patch_without_phone_still_works_on_phoneless_address(self):
        """Older addresses can be edited, and can get their phone added."""
        address = CustomerAddress.objects.create(
            customer=self.profile, address_type="SHIPPING",
            first_name="Old", city="Dhaka",
        )
        url = f"{self.list_url}{address.id}/"
        city = self.client.patch(url, {"city": "Khulna"}, format="json")
        phone = self.client.patch(
            url, {"phone": "01711000000"}, format="json")
        self.assertEqual(city.status_code, status.HTTP_200_OK)
        self.assertEqual(phone.status_code, status.HTTP_200_OK)
        self.assertEqual(phone.data["phone"], "01711000000")


class CustomerProfilePhoneTestCase(TestCase):
    """Staff-created customers need a phone (issue #630)."""

    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_superuser(
            username="owner-phone@example.com",
            email="owner-phone@example.com",
            password="TestPass123!",
        )
        self.client.force_authenticate(user=self.owner)
        self.url = "/api/v1/customers/"

    def test_create_requires_phone(self):
        resp = self.client.post(
            self.url, {"first_name": "Walk", "customer_type": "POS"},
            format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_stores_normalised_phone(self):
        resp = self.client.post(self.url, {
            "first_name": "Walk", "phone": "01711-000 000",
        }, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            CustomerProfile.objects.filter(phone="01711000000").exists())

    def test_update_cannot_clear_phone(self):
        user = User.objects.create_user(
            username="walk-phone@example.com",
            email="walk-phone@example.com",
        )
        profile = CustomerProfile.objects.create(
            user=user, phone="01711000000")
        resp = self.client.patch(
            f"{self.url}{profile.id}/", {"phone": ""}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        resp = self.client.patch(
            f"{self.url}{profile.id}/", {"notes": "VIP"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class CustomerAddressAutoProvisionTestCase(TestCase):
    """Address creation provisions the customer profile."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="nopfile@example.com",
            email="nopfile@example.com",
            first_name="No",
            last_name="Profile",
            password="TestPass123!",
        )
        self.client.force_authenticate(user=self.user)
        self.list_url = "/api/v1/customer-addresses/"

    def _address_payload(self):
        return {
            "address_type": "BILLING",
            "first_name": "John",
            "last_name": "Doe",
            "address_1": "123 Main St",
            "city": "Dhaka",
            "state": "Dhaka",
            "postcode": "1205",
            "country": "BD",
            "phone": "+8801700000000",
        }

    def test_create_address_provisions_customer_profile(self):
        """POST by a non-customer creates the profile too."""
        resp = self.client.post(
            self.list_url, self._address_payload(), format="json"
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        profile = CustomerProfile.objects.get(user=self.user)
        self.assertEqual(profile.customer_type, "WEBSITE")
        self.assertTrue(profile.is_active)
        self.assertEqual(profile.phone, "+8801700000000")
        address = CustomerAddress.objects.get(
            customer=profile
        )
        self.assertEqual(address.address_type, "BILLING")

    def test_create_address_rejects_inactive_profile(self):
        """Inactive profile: 400, no new profile, no address."""
        CustomerProfile.objects.create(
            user=self.user,
            customer_type="WEBSITE",
            is_active=False,
        )
        resp = self.client.post(
            self.list_url, self._address_payload(), format="json"
        )
        self.assertEqual(
            resp.status_code, status.HTTP_400_BAD_REQUEST
        )
        self.assertEqual(
            CustomerProfile.objects.filter(
                user=self.user
            ).count(),
            1,
        )
        self.assertEqual(CustomerAddress.objects.count(), 0)

    def test_list_without_profile_returns_empty(self):
        """GET list by a non-customer: empty, no provisioning."""
        resp = self.client.get(self.list_url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["results"]), 0)
        self.assertFalse(
            CustomerProfile.objects.filter(
                user=self.user
            ).exists()
        )


class CustomerSignupReportAPITestCase(TestCase):
    """Test cases for GET /api/v1/customers/reports/new-customers/."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="reporter@example.com",
            email="reporter@example.com",
            password="TestPass123!",
        )
        self.client.force_authenticate(user=self.user)
        self.url = "/api/v1/customers/reports/new-customers/"

    def _create_profile_on(self, day, *, is_active=True, suffix=""):
        user = User.objects.create_user(
            username=f"signup{suffix}{day.isoformat()}@example.com",
            email=f"signup{suffix}{day.isoformat()}@example.com",
            password="TestPass123!",
        )
        profile = CustomerProfile.objects.create(
            user=user, customer_type="WEBSITE", is_active=is_active,
        )
        CustomerProfile.objects.filter(pk=profile.pk).update(
            created_at=timezone.now().replace(
                hour=12, minute=0, second=0, microsecond=0,
            ) - timedelta(days=(timezone.now().date() - day).days),
        )
        return profile

    def test_requires_authentication(self):
        self.client.force_authenticate(user=None)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_default_days_window(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["success"])
        self.assertEqual(resp.data["data"]["period"]["days"], 90)
        self.assertEqual(len(resp.data["data"]["daily_trend"]), 90)

    def test_counts_signups_per_day_and_zero_fills(self):
        today = timezone.now().date()
        self._create_profile_on(today)
        self._create_profile_on(today, suffix="b")
        self._create_profile_on(today - timedelta(days=2))

        resp = self.client.get(f"{self.url}?days=5")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        trend = {
            row["date"]: row["count"]
            for row in resp.data["data"]["daily_trend"]
        }
        self.assertEqual(len(trend), 5)
        self.assertEqual(trend[str(today)], 2)
        self.assertEqual(trend[str(today - timedelta(days=2))], 1)
        self.assertEqual(trend[str(today - timedelta(days=1))], 0)

    def test_excludes_inactive_profiles(self):
        today = timezone.now().date()
        self._create_profile_on(today, is_active=False)

        resp = self.client.get(f"{self.url}?days=5")
        trend = {
            row["date"]: row["count"]
            for row in resp.data["data"]["daily_trend"]
        }
        self.assertEqual(trend[str(today)], 0)

    def test_rejects_days_over_max(self):
        resp = self.client.get(f"{self.url}?days=400")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)