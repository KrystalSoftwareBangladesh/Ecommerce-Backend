from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIClient
from rest_framework import status

from user_api.models import User
from customer_api.models import CustomerProfile, CustomerAddress
from customer_api.services import get_monthly_signup_report, get_signup_report
from shipping_api.models import ShippingZone
from sale_api.models import Sale, SaleStatus
from cart_api.models import Cart, CartItem
from EcommerceBackend.core.choices import CartStatus
from product_api.models import Product
from wishlist_api.models import Wishlist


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
        self.user.user_permissions.add(Permission.objects.get(
            codename="view_customerprofile"
        ))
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
        # The report counts by the account's registration time
        # (`User.date_joined`); the profile row keeps "now".
        User.objects.filter(pk=user.pk).update(
            date_joined=timezone.now().replace(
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


class SignupReportServiceTests(TestCase):
    """The zero-filled daily trend behind the new-customers report."""

    def _signup(self, name, joined, **profile):
        user = User.objects.create_user(
            username=f"{name}@example.com",
            email=f"{name}@example.com",
            password="TestPass123!",
        )
        CustomerProfile.objects.create(
            user=user, customer_type="WEBSITE", **profile
        )
        User.objects.filter(pk=user.pk).update(date_joined=joined)

    def test_fills_every_day_with_zero_and_counts_signups(self):
        today = date(2026, 12, 20)
        noon = timezone.make_aware(
            timezone.datetime(2026, 12, 18, 12, 0)
        )
        self._signup("a", noon)
        self._signup("b", noon)
        self._signup("c", noon - timedelta(days=9))  # outside the window

        report = get_signup_report(3, today=today)

        self.assertEqual(report["period"], {
            "days": 3,
            "start_date": date(2026, 12, 18),
            "end_date": today,
        })
        self.assertEqual(report["daily_trend"], [
            {"date": date(2026, 12, 18), "count": 2},
            {"date": date(2026, 12, 19), "count": 0},
            {"date": date(2026, 12, 20), "count": 0},
        ])

    def test_inactive_profiles_are_not_counted(self):
        today = date(2026, 12, 20)
        noon = timezone.make_aware(
            timezone.datetime(2026, 12, 20, 12, 0)
        )
        self._signup("gone", noon, is_active=False)

        report = get_signup_report(1, today=today)

        self.assertEqual(
            report["daily_trend"], [{"date": today, "count": 0}]
        )


class CustomerOverviewTestCase(TestCase):
    """GET /api/v1/customers/reports/overview/ (issue #733)."""

    url = "/api/v1/customers/reports/overview/"

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="ov-staff", email="ov-staff@example.com",
            password="pass12345")
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=["view_customerprofile", "view_sale"],
            content_type__app_label__in=["customer_api", "sale_api"]))
        self.client.force_authenticate(self.staff)
        self.count = 0

    def customer(self, phone=None, email=None, days_old=100, **extra):
        """`email=False` means the account has no email (NULL)."""
        self.count += 1
        user = User.objects.create_user(
            username=f"ov-{self.count}",
            email=email or f"ov-{self.count}@x.com",
            password="pass12345", phone=phone)
        if email is False:
            User.objects.filter(pk=user.pk).update(email=None)
        profile = CustomerProfile.objects.create(
            user=user, customer_type="WEBSITE", **extra)
        # "New" counts use `User.date_joined`; the profile row keeps "now".
        User.objects.filter(pk=user.pk).update(
            date_joined=timezone.now() - timedelta(days=days_old))
        return profile

    def sale(self, customer, status_value=SaleStatus.DELIVERED, **extra):
        return Sale.objects.create(
            customer=customer, sale_date=date(2026, 12, 1),
            status=status_value, channel=Sale.SaleChannel.WEBSITE,
            subtotal_amount=Decimal("100"), total_amount=Decimal("100"),
            **extra)

    def get(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.content)
        return resp.json()

    def test_an_empty_store_has_counts_of_zero_and_no_rates(self):
        data = self.get()
        self.assertEqual(data["total_customers"], 0)
        self.assertEqual(data["total_orders"], 0)
        for key in ("conversion_rate", "repeat_rate", "valid_phone_rate",
                    "valid_email_rate", "reachable_rate"):
            self.assertIsNone(data[key], key)

    def test_totals_and_new_customers(self):
        self.customer(days_old=3)
        self.customer(days_old=20)
        self.customer(days_old=200)
        self.customer(days_old=1, is_active=False)  # deleted: not counted

        data = self.get()

        self.assertEqual(data["total_customers"], 3)
        self.assertEqual(data["new_last_7_days"], 1)
        self.assertEqual(data["new_last_30_days"], 2)

    def test_ordering_and_repeat_customers(self):
        self.customer()  # never ordered
        one = self.customer()
        two = self.customer()
        three = self.customer()
        cancelled_only = self.customer()
        self.sale(one)
        self.sale(two)
        self.sale(two, SaleStatus.PENDING)
        self.sale(two, SaleStatus.CANCELLED)   # does not count
        for _ in range(3):
            self.sale(three, SaleStatus.CONFIRMED)
        self.sale(cancelled_only, SaleStatus.CANCELLED)
        self.sale(cancelled_only, SaleStatus.RETURNED)
        self.sale(one, SaleStatus.DELIVERED, is_active=False)  # deleted

        data = self.get()

        self.assertEqual(data["total_customers"], 5)
        self.assertEqual(data["total_orders"], 6)
        self.assertEqual(data["ordering_customers"], 3)
        self.assertEqual(data["conversion_rate"], "60.0")
        self.assertEqual(data["repeat_customers"], 2)
        # Out of the ordering customers, not out of everyone.
        self.assertEqual(data["repeat_rate"], "66.7")

    def test_has_ordered_filter_matches_the_ordering_customers(self):
        never = self.customer()
        ordered = self.customer()
        pending = self.customer()
        cancelled = self.customer()
        returned = self.customer()
        deleted_order = self.customer()
        self.sale(ordered)
        self.sale(pending, SaleStatus.PENDING)
        self.sale(cancelled, SaleStatus.CANCELLED)
        self.sale(returned, SaleStatus.RETURNED)
        self.sale(deleted_order, is_active=False)
        listing = "/api/v1/customers/"

        yes = self.client.get(f"{listing}?has_ordered=true")
        no = self.client.get(f"{listing}?has_ordered=false")
        both = self.client.get(listing)

        self.assertEqual(
            {r["id"] for r in yes.data["results"]}, {ordered.id, pending.id})
        self.assertEqual(
            {r["id"] for r in no.data["results"]},
            {never.id, cancelled.id, returned.id, deleted_order.id})
        self.assertEqual(both.data["count"], 6)
        # The same number the overview card shows.
        self.assertEqual(
            yes.data["count"], self.get()["ordering_customers"])

    def test_has_ordered_ignores_an_inactive_profile(self):
        gone = self.customer()
        self.sale(gone)
        CustomerProfile.objects.filter(pk=gone.pk).update(is_active=False)

        yes = self.client.get("/api/v1/customers/?has_ordered=true")

        self.assertNotIn(gone.id, {r["id"] for r in yes.data["results"]})
        self.assertEqual(
            yes.data["count"], self.get()["ordering_customers"])

    def test_repeat_customer_filter_matches_the_overview(self):
        once = self.customer()
        twice = self.customer()
        cancelled_twice = self.customer()
        self.sale(once)
        self.sale(twice)
        self.sale(twice, SaleStatus.PENDING)
        self.sale(cancelled_twice)
        self.sale(cancelled_twice, SaleStatus.CANCELLED)
        listing = "/api/v1/customers/"

        yes = self.client.get(f"{listing}?repeat_customer=true")
        no = self.client.get(f"{listing}?repeat_customer=false")

        self.assertEqual({r["id"] for r in yes.data["results"]}, {twice.id})
        self.assertEqual(
            {r["id"] for r in no.data["results"]},
            {once.id, cancelled_twice.id})
        self.assertEqual(
            yes.data["count"], self.get()["repeat_customers"])

    def test_reachable_filter_matches_the_overview(self):
        both = self.customer(phone="+8801711000101", email="b@example.com")
        phone_only = self.customer(phone="+8801711000102", email=False)
        email_only = self.customer(email="e@example.com")
        bad_email = self.customer(email="not-an-email")
        listing = "/api/v1/customers/"

        yes = self.client.get(f"{listing}?reachable=true")
        no = self.client.get(f"{listing}?reachable=false")

        self.assertEqual(
            {r["id"] for r in yes.data["results"]},
            {both.id, phone_only.id, email_only.id})
        self.assertEqual({r["id"] for r in no.data["results"]},
                         {bad_email.id})
        self.assertEqual(
            yes.data["count"], self.get()["reachable_customers"])

    def test_has_ordered_counts_a_customer_once(self):
        buyer = self.customer()
        for _ in range(3):
            self.sale(buyer)
        resp = self.client.get("/api/v1/customers/?has_ordered=true")
        self.assertEqual(resp.data["count"], 1)

    def test_orders_of_a_deleted_customer_are_ignored(self):
        gone = self.customer(is_active=False)
        self.sale(gone)
        live = self.customer()
        self.sale(live)
        data = self.get()
        self.assertEqual(data["total_customers"], 1)
        self.assertEqual(data["ordering_customers"], 1)

    def test_reachable_contacts(self):
        self.customer(phone="+8801711000201", email="a@example.com")
        self.customer(phone="+880 1711-000202", email=False)
        self.customer(phone=None, email="b@example.com")
        self.customer(phone="017abc", email="not-an-email")
        self.customer(phone=None, email=False)

        data = self.get()

        self.assertEqual(data["total_customers"], 5)
        self.assertEqual(data["valid_phone_customers"], 2)
        self.assertEqual(data["valid_phone_rate"], "40.0")
        self.assertEqual(data["valid_email_customers"], 2)
        self.assertEqual(data["valid_email_rate"], "40.0")
        self.assertEqual(data["reachable_customers"], 3)
        self.assertEqual(data["reachable_rate"], "60.0")

    def test_needs_both_permissions(self):
        for missing in ("view_customerprofile", "view_sale"):
            user = User.objects.create_user(
                username=f"no-{missing}", email=f"no-{missing}@x.com",
                password="pass12345")
            user.user_permissions.add(*Permission.objects.filter(
                codename__in=["view_customerprofile", "view_sale"],
                content_type__app_label__in=["customer_api", "sale_api"],
            ).exclude(codename=missing))
            self.client.force_authenticate(User.objects.get(pk=user.pk))
            self.assertEqual(
                self.client.get(self.url).status_code,
                status.HTTP_403_FORBIDDEN, msg=missing)

    def test_a_customer_cannot_read_it(self):
        self.client.force_authenticate(self.customer().user)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_403_FORBIDDEN)


class CustomerSummaryAPITestCase(TestCase):
    """GET /api/v1/customers/{id}/summary/"""

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="summary-staff",
            email="summary-staff@example.com",
            password="pass12345",
        )
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=["view_customerprofile", "view_sale"],
            content_type__app_label__in=["customer_api", "sale_api"],
        ))
        buyer = User.objects.create_user(
            username="summary-buyer",
            email="summary-buyer@example.com",
            password="pass12345",
        )
        self.customer = CustomerProfile.objects.create(
            user=buyer, phone="01711000000", customer_type="WEBSITE"
        )
        self.url = f"/api/v1/customers/{self.customer.id}/summary/"

    def make_sale(self, status_value, total, sale_date=None, **extra):
        return Sale.objects.create(
            customer=self.customer,
            sale_date=sale_date or date(2026, 12, 1),
            status=status_value,
            channel=Sale.SaleChannel.WEBSITE,
            subtotal_amount=Decimal(total),
            total_amount=Decimal(total),
            **extra,
        )

    def test_figures_follow_the_rules(self):
        self.make_sale(SaleStatus.DELIVERED, "1000.00")
        self.make_sale(SaleStatus.DELIVERED, "500.00")
        self.make_sale(SaleStatus.DELIVERED, "250.50")
        self.make_sale(SaleStatus.RETURNED, "900.00")
        self.make_sale(SaleStatus.CANCELLED, "700.00")
        latest = self.make_sale(
            SaleStatus.PENDING, "300.00", sale_date=date(2026, 12, 9)
        )
        # Soft-deleted orders count nowhere.
        self.make_sale(
            SaleStatus.DELIVERED, "9999.00",
            sale_date=date(2026, 12, 10), is_active=False,
        )

        self.client.force_authenticate(self.staff)
        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data["customer_id"], self.customer.id)
        self.assertEqual(data["net_ltv"], "1750.50")
        self.assertEqual(data["average_order_value"], "583.50")
        self.assertEqual(data["total_orders"], 6)
        self.assertEqual(data["cancelled_orders"], 1)
        self.assertEqual(data["delivered_orders"], 3)
        self.assertEqual(data["returned_orders"], 1)
        self.assertEqual(data["return_rate"], "25.0")
        self.assertEqual(data["last_order"]["id"], latest.id)
        self.assertEqual(data["last_order"]["status"], "PENDING")
        self.assertEqual(data["last_order"]["sale_date"], "2026-12-09")

    def test_customer_without_orders(self):
        self.client.force_authenticate(self.staff)
        data = self.client.get(self.url).json()

        self.assertEqual(data["net_ltv"], "0.00")
        self.assertIsNone(data["average_order_value"])
        self.assertEqual(data["total_orders"], 0)
        self.assertIsNone(data["return_rate"])
        self.assertIsNone(data["last_order"])

    def test_lifetime_total_beyond_one_order_capacity(self):
        # Two orders at the largest whole-unit total sum past the 15 digits
        # one order can hold; the summary must still answer.
        biggest = "9999999999999.00"
        self.make_sale(SaleStatus.DELIVERED, biggest)
        self.make_sale(SaleStatus.DELIVERED, biggest)
        self.client.force_authenticate(self.staff)
        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data["net_ltv"], "19999999999998.00")
        self.assertEqual(data["average_order_value"], biggest)

    def test_requires_both_view_permissions(self):
        self.client.force_authenticate(self.staff)
        self.staff.user_permissions.remove(*Permission.objects.filter(
            codename="view_sale"
        ))
        staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(staff)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # The customer themselves cannot read it either.
        self.client.force_authenticate(self.customer.user)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.client.force_authenticate(None)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_unknown_customer_is_404(self):
        self.client.force_authenticate(self.staff)
        resp = self.client.get("/api/v1/customers/999999/summary/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_query_count_is_fixed(self):
        for _ in range(5):
            self.make_sale(SaleStatus.DELIVERED, "100.00")
        self.client.force_authenticate(self.staff)
        # 2 permission lookups, profile, aggregate, last order, and the
        # request-log insert: fixed, whatever the number of orders.
        with self.assertNumQueries(6):
            self.client.get(self.url)


class CustomerChangePhoneTestCase(TestCase):
    """PATCH /api/v1/customers/{id}/phone/ (issue #731)."""

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="phone-staff", email="phone-staff@example.com",
            password="pass12345")
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=["view_customerprofile", "change_customer_phone"]))
        self.customer = self._customer("phone-buyer", "+8801711000100")
        self.url = f"/api/v1/customers/{self.customer.id}/phone/"
        self.client.force_authenticate(self.staff)

    def _customer(self, name, phone=None, role="CUSTOMER"):
        user = User.objects.create_user(
            username=name, email=f"{name}@example.com",
            password="pass12345", phone=phone, role=role)
        return CustomerProfile.objects.create(
            user=user, phone="01799999999", customer_type="WEBSITE")

    def _patch(self, phone):
        return self.client.patch(self.url, {"phone": phone}, format="json")

    def test_changes_the_user_phone_only(self):
        resp = self._patch("+8801711000101")

        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.json())
        self.assertEqual(resp.json()["phone"], "+8801711000101")
        self.customer.refresh_from_db()
        self.customer.user.refresh_from_db()
        self.assertEqual(self.customer.user.phone, "+8801711000101")
        self.assertEqual(self.customer.phone, "01799999999")

    def test_separators_are_removed(self):
        resp = self._patch("+880 1711-000102")
        self.assertEqual(resp.json()["phone"], "+8801711000102")

    def test_the_new_phone_starts_unverified(self):
        from datetime import timedelta
        from django.utils import timezone
        from sms_api.models import PhoneVerification
        PhoneVerification.objects.create(
            user=self.customer.user, phone="+8801711000100", code_hash="x",
            expires_at=timezone.now() + timedelta(minutes=10),
            verified_at=timezone.now())
        detail = f"/api/v1/customers/{self.customer.id}/"
        self.assertTrue(self.client.get(detail).json()["phone_verified"])

        resp = self._patch("+8801711000103")

        self.assertFalse(resp.json()["phone_verified"])

    def test_the_same_number_is_accepted_and_changes_nothing(self):
        resp = self._patch("+8801711000100")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.json()["phone"], "+8801711000100")

    def test_an_invalid_blank_or_missing_phone_is_refused(self):
        for bad in ("017abc", "12345", "01711000104", "", "   "):
            self.assertEqual(
                self._patch(bad).status_code, status.HTTP_400_BAD_REQUEST,
                msg=repr(bad))
        self.assertEqual(
            self.client.patch(self.url, {}, format="json").status_code,
            status.HTTP_400_BAD_REQUEST)
        self.customer.user.refresh_from_db()
        self.assertEqual(self.customer.user.phone, "+8801711000100")

    def test_a_number_another_user_has_is_refused(self):
        self._customer("phone-other", "+8801711000105")
        resp = self._patch("+8801711000105")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.customer.user.refresh_from_db()
        self.assertEqual(self.customer.user.phone, "+8801711000100")

    def test_a_customer_with_no_phone_can_be_given_one(self):
        bare = self._customer("phone-bare")
        resp = self.client.patch(
            f"/api/v1/customers/{bare.id}/phone/",
            {"phone": "+8801711000106"}, format="json")
        self.assertEqual(resp.json()["phone"], "+8801711000106")

    def test_a_staff_or_owner_account_is_refused(self):
        for role, phone in (("STAFF", "+8801711000107"),
                            ("OWNER", "+8801711000117")):
            account = self._customer(
                f"acct-{role.lower()}", phone, role=role)
            resp = self.client.patch(
                f"/api/v1/customers/{account.id}/phone/",
                {"phone": "+8801711000108"}, format="json")
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
            account.user.refresh_from_db()
            self.assertEqual(account.user.phone, phone)

    def test_needs_both_permissions(self):
        for missing in ("view_customerprofile", "change_customer_phone"):
            user = User.objects.create_user(
                username=f"no-{missing}", email=f"no-{missing}@example.com",
                password="pass12345")
            user.user_permissions.add(*Permission.objects.filter(
                codename__in=["view_customerprofile",
                              "change_customer_phone"]).exclude(
                codename=missing))
            self.client.force_authenticate(User.objects.get(pk=user.pk))
            self.assertEqual(
                self._patch("+8801711000109").status_code,
                status.HTTP_403_FORBIDDEN, msg=missing)

    def test_change_customerprofile_alone_is_not_enough(self):
        user = User.objects.create_user(
            username="edit-only", email="edit-only@example.com",
            password="pass12345")
        user.user_permissions.add(*Permission.objects.filter(
            codename__in=["view_customerprofile", "change_customerprofile"]))
        self.client.force_authenticate(User.objects.get(pk=user.pk))
        self.assertEqual(
            self._patch("+8801711000110").status_code,
            status.HTTP_403_FORBIDDEN)

    def test_a_customer_cannot_change_their_own_phone_here(self):
        self.client.force_authenticate(self.customer.user)
        self.assertEqual(
            self._patch("+8801711000111").status_code,
            status.HTTP_403_FORBIDDEN)


class CustomerAddressesForStaffTestCase(TestCase):
    """GET /api/v1/customers/{id}/addresses/ (issue #728)."""

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="addr-staff", email="addr-staff@example.com",
            password="pass12345")
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=["view_customerprofile", "view_customeraddress"]))
        self.customer = self._customer("addr-buyer")
        self.other = self._customer("addr-other")
        self.url = f"/api/v1/customers/{self.customer.id}/addresses/"
        self.client.force_authenticate(self.staff)

    def _customer(self, name):
        user = User.objects.create_user(
            username=name, email=f"{name}@example.com",
            password="pass12345")
        return CustomerProfile.objects.create(
            user=user, customer_type="WEBSITE")

    def _address(self, customer, line, **extra):
        fields = {"address_type": "SHIPPING", **extra}
        return CustomerAddress.objects.create(
            customer=customer, first_name="Rina", last_name="Akter",
            phone="01711000000", address_1=line, city="Dhaka",
            country="BD", **fields)

    def test_lists_active_addresses_newest_first(self):
        first = self._address(self.customer, "House 1")
        billing = self._address(
            self.customer, "House 2", address_type="BILLING")
        self._address(self.customer, "Gone", is_active=False)
        self._address(self.other, "Someone else")

        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [row["id"] for row in resp.json()], [billing.id, first.id])
        self.assertEqual(resp.json()[0]["address_type"], "BILLING")
        self.assertEqual(resp.json()[1]["address_1"], "House 1")

    def test_a_customer_without_addresses_gets_an_empty_list(self):
        self.assertEqual(self.client.get(self.url).json(), [])

    def test_needs_both_view_permissions(self):
        self.staff.user_permissions.remove(*Permission.objects.filter(
            codename="view_customeraddress"))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(self.staff)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_403_FORBIDDEN)

    def test_a_customer_cannot_read_it(self):
        self.client.force_authenticate(self.customer.user)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_403_FORBIDDEN)


class CustomerCartWishlistAPITestCase(TestCase):
    """GET /api/v1/customers/{id}/cart/ and /wishlist/"""

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="activity-staff",
            email="activity-staff@example.com",
            password="pass12345",
        )
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=[
                "view_customerprofile", "view_cart", "view_wishlist",
            ],
        ))
        self.buyer = User.objects.create_user(
            username="activity-buyer",
            email="activity-buyer@example.com",
            password="pass12345",
        )
        self.customer = CustomerProfile.objects.create(
            user=self.buyer, phone="01711000000", customer_type="WEBSITE"
        )
        self.widget = Product.objects.create(
            name="Widget", slug="widget",
            current_selling_price=Decimal("100.00"),
        )
        self.gadget = Product.objects.create(
            name="Gadget", slug="gadget",
            current_selling_price=Decimal("250.50"),
        )
        self.cart_url = f"/api/v1/customers/{self.customer.id}/cart/"
        self.wishlist_url = (
            f"/api/v1/customers/{self.customer.id}/wishlist/"
        )
        self.client.force_authenticate(self.staff)

    def test_cart_shows_only_active_cart_and_items(self):
        old = Cart.objects.create(
            created_by=self.buyer, status=CartStatus.CHECKED_OUT
        )
        CartItem.objects.create(cart=old, product=self.gadget, quantity=9)
        cart = Cart.objects.create(created_by=self.buyer)
        CartItem.objects.create(cart=cart, product=self.widget, quantity=2)
        CartItem.objects.create(cart=cart, product=self.gadget, quantity=1)
        CartItem.objects.create(
            cart=cart, product=self.gadget, quantity=5, is_active=False
        )

        resp = self.client.get(self.cart_url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data["id"], cart.id)
        self.assertEqual(
            [item["product"]["name"] for item in data["items"]],
            ["Widget", "Gadget"],
        )
        self.assertEqual(data["items"][0]["line_total"], "200.00")
        self.assertEqual(data["total_quantity"], 3)
        self.assertEqual(data["subtotal"], "450.50")
        self.assertEqual(
            set(data["items"][0]["product"]),
            {"id", "name", "slug", "current_selling_price",
             "default_image"},
        )

    def test_empty_cart_is_not_created(self):
        resp = self.client.get(self.cart_url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.json()["id"])
        self.assertEqual(resp.json()["items"], [])
        self.assertEqual(resp.json()["subtotal"], "0.00")
        self.assertFalse(Cart.objects.filter(created_by=self.buyer).exists())

    def test_wishlist_lists_active_items_newest_first(self):
        Wishlist.objects.create(created_by=self.buyer, product=self.widget)
        Wishlist.objects.create(created_by=self.buyer, product=self.gadget)
        Wishlist.objects.create(
            created_by=self.staff, product=self.widget
        )

        resp = self.client.get(self.wishlist_url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertEqual(data["count"], 2)
        self.assertEqual(
            [item["product"]["name"] for item in data["results"]],
            ["Gadget", "Widget"],
        )

    def test_each_endpoint_needs_its_own_permission(self):
        self.staff.user_permissions.remove(*Permission.objects.filter(
            codename="view_wishlist"
        ))
        staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(staff)
        self.assertEqual(
            self.client.get(self.wishlist_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get(self.cart_url).status_code,
            status.HTTP_200_OK,
        )

        # The customer cannot read their own data through these.
        self.client.force_authenticate(self.buyer)
        for url in (self.cart_url, self.wishlist_url):
            self.assertEqual(
                self.client.get(url).status_code,
                status.HTTP_403_FORBIDDEN,
            )


class CustomerProfilePermissionTestCase(TestCase):
    """Who may list, view, edit, create and delete customer profiles."""

    url = "/api/v1/customers/"

    def setUp(self):
        self.client = APIClient()
        self.customer_user = User.objects.create_user(
            username="perm-customer@example.com",
            email="perm-customer@example.com",
        )
        self.own = CustomerProfile.objects.create(
            user=self.customer_user, phone="01711000001"
        )
        other_user = User.objects.create_user(
            username="perm-other@example.com",
            email="perm-other@example.com",
        )
        self.other = CustomerProfile.objects.create(
            user=other_user, phone="01711000002"
        )

    def staff_with(self, *codenames):
        user = User.objects.create_user(
            username=f"perm-staff-{'-'.join(codenames) or 'none'}",
            email=f"perm-staff-{len(codenames)}@example.com",
        )
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="customer_api",
            codename__in=codenames,
        ))
        return User.objects.get(pk=user.pk)

    def test_customer_cannot_list_or_read_the_report(self):
        self.client.force_authenticate(self.customer_user)
        for url in (self.url, f"{self.url}reports/new-customers/"):
            self.assertEqual(
                self.client.get(url).status_code,
                status.HTTP_403_FORBIDDEN,
            )

    def test_customer_can_view_and_edit_only_their_own_profile(self):
        self.client.force_authenticate(self.customer_user)
        own_url = f"{self.url}{self.own.id}/"
        other_url = f"{self.url}{self.other.id}/"

        self.assertEqual(
            self.client.get(own_url).status_code, status.HTTP_200_OK
        )
        self.assertEqual(
            self.client.patch(
                own_url, {"first_name": "Own"}, format="json"
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.client.get(other_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.patch(
                other_url, {"first_name": "X"}, format="json"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.delete(own_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_staff_view_permission_lists_and_views_any_customer(self):
        self.client.force_authenticate(
            self.staff_with("view_customerprofile")
        )
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.json()["count"], 2)
        self.assertEqual(
            self.client.get(f"{self.url}{self.other.id}/").status_code,
            status.HTTP_200_OK,
        )
        # Viewing does not allow editing, creating or deleting.
        other_url = f"{self.url}{self.other.id}/"
        self.assertEqual(
            self.client.patch(
                other_url, {"notes": "x"}, format="json"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                self.url, {"first_name": "New", "phone": "01711000003"},
                format="json",
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.delete(other_url).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_staff_without_permission_is_refused(self):
        self.client.force_authenticate(self.staff_with())
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get(f"{self.url}{self.other.id}/").status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_staff_add_change_delete_permissions(self):
        self.client.force_authenticate(self.staff_with(
            "add_customerprofile",
            "change_customerprofile",
            "delete_customerprofile",
        ))
        other_url = f"{self.url}{self.other.id}/"
        self.assertEqual(
            self.client.post(
                self.url, {"first_name": "New", "phone": "01711000003"},
                format="json",
            ).status_code,
            status.HTTP_201_CREATED,
        )
        self.assertEqual(
            self.client.patch(
                other_url, {"notes": "Called"}, format="json"
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.client.delete(other_url).status_code,
            status.HTTP_204_NO_CONTENT,
        )
        self.other.refresh_from_db()
        self.assertFalse(self.other.is_active)

    def test_customer_edit_ignores_type_and_staff_note(self):
        self.own.notes = "Asked for a call back"
        self.own.customer_type = "POS"
        self.own.save()
        self.client.force_authenticate(self.customer_user)

        resp = self.client.patch(
            f"{self.url}{self.own.id}/",
            {
                "first_name": "Renamed",
                "notes": "",
                "customer_type": "FACEBOOK",
            },
            format="json",
        )

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.own.refresh_from_db()
        self.assertEqual(self.own.user.first_name, "Renamed")
        self.assertEqual(self.own.notes, "Asked for a call back")
        self.assertEqual(self.own.customer_type, "POS")

    def test_staff_edit_changes_note_but_never_type(self):
        self.client.force_authenticate(
            self.staff_with("change_customerprofile")
        )

        resp = self.client.patch(
            f"{self.url}{self.other.id}/",
            {"notes": "Prefers evening delivery",
             "customer_type": "FACEBOOK"},
            format="json",
        )

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.other.refresh_from_db()
        self.assertEqual(self.other.notes, "Prefers evening delivery")
        self.assertEqual(self.other.customer_type, "POS")  # model default

    def test_staff_sets_type_on_create(self):
        self.client.force_authenticate(
            self.staff_with("add_customerprofile")
        )
        resp = self.client.post(
            self.url,
            {"first_name": "Shop", "phone": "01711000009",
             "customer_type": "POS"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(CustomerProfile.objects.filter(
            phone="01711000009", customer_type="POS"
        ).exists())

    def test_anonymous_is_refused(self):
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )


class CustomerDuplicateFilterTestCase(TestCase):
    """`duplicate_phone` / `duplicate_email` on GET /api/v1/customers/."""

    url = "/api/v1/customers/"

    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_superuser(
            username="dup-owner@example.com",
            email="dup-owner@example.com",
            password="TestPass123!",
        )
        self.client.force_authenticate(user=self.owner)

    def _profile(self, suffix, *, phone=None, email=None):
        email = email or f"dup-{suffix}@example.com"
        user = User.objects.create_user(
            username=email, email=email, password="TestPass123!",
        )
        return CustomerProfile.objects.create(user=user, phone=phone)

    def test_has_phone_reads_the_user_phone_only(self):
        with_phone = self._profile("p1")
        with_phone.user.phone = "+8801711000020"
        with_phone.user.save()
        # Only the profile has a phone: it does not count.
        profile_only = self._profile("p2", phone="01711000021")
        none = self._profile("p3")
        empty = self._profile("p4")
        User.objects.filter(pk=empty.user_id).update(phone="")

        yes = self.client.get(f"{self.url}?has_phone=true")
        no = self.client.get(f"{self.url}?has_phone=false")
        both = self.client.get(self.url)

        self.assertEqual(
            {r["id"] for r in yes.data["results"]}, {with_phone.id})
        self.assertEqual(
            {r["id"] for r in no.data["results"]},
            {profile_only.id, none.id, empty.id})
        self.assertEqual(both.data["count"], 4)

    def test_phone_valid_checks_the_user_phone_only(self):
        def with_phone(suffix, phone):
            profile = self._profile(suffix)
            User.objects.filter(pk=profile.user_id).update(phone=phone)
            return profile

        good = with_phone("v1", "+8801711000030")
        spaced = with_phone("v2", "+880 1711-000031")
        letters = with_phone("v4", "017abc")
        short = with_phone("v5", "12345")
        # A valid profile phone does not count: only User.phone is read.
        profile_only = self._profile("v6", phone="01711000033")
        none = self._profile("v7")

        yes = self.client.get(f"{self.url}?phone_valid=true")
        no = self.client.get(f"{self.url}?phone_valid=false")
        both = self.client.get(self.url)

        self.assertEqual(
            {r["id"] for r in yes.data["results"]}, {good.id, spaced.id})
        self.assertEqual(
            {r["id"] for r in no.data["results"]}, {letters.id, short.id})
        self.assertEqual(both.data["count"], 6)
        for profile in (profile_only, none):
            self.assertNotIn(
                profile.id,
                {r["id"] for r in yes.data["results"] + no.data["results"]})

    def test_has_shipping_address_counts_active_shipping_addresses_only(self):
        def address(profile, **extra):
            fields = {"address_type": "SHIPPING", **extra}
            return CustomerAddress.objects.create(
                customer=profile, first_name="Rina", last_name="Akter",
                phone="01711000000", address_1="House 1", city="Dhaka",
                country="BD", **fields)

        shipping = self._profile("sa1")
        twice = self._profile("sa2")
        billing_only = self._profile("sa3")
        inactive = self._profile("sa4")
        deleted = self._profile("sa5")
        none = self._profile("sa6")
        address(shipping)
        address(twice)
        address(twice)
        address(billing_only, address_type="BILLING")
        address(inactive, is_active=False)
        address(deleted, deleted_at=timezone.now())

        yes = self.client.get(f"{self.url}?has_shipping_address=true")
        no = self.client.get(f"{self.url}?has_shipping_address=false")
        both = self.client.get(self.url)

        self.assertEqual(
            [r["id"] for r in yes.data["results"]].count(twice.id), 1)
        self.assertEqual(
            {r["id"] for r in yes.data["results"]}, {shipping.id, twice.id})
        self.assertEqual(
            {r["id"] for r in no.data["results"]},
            {billing_only.id, inactive.id, deleted.id, none.id})
        self.assertEqual(both.data["count"], 6)

    def test_has_email_true_false_and_omitted(self):
        with_email = self._profile("m1")
        none = self._profile("m2")
        User.objects.filter(pk=none.user_id).update(email=None)
        empty = self._profile("m3")
        User.objects.filter(pk=empty.user_id).update(email="")

        yes = self.client.get(f"{self.url}?has_email=true")
        no = self.client.get(f"{self.url}?has_email=false")
        both = self.client.get(self.url)

        self.assertEqual(
            {r["id"] for r in yes.data["results"]}, {with_email.id})
        self.assertEqual(
            {r["id"] for r in no.data["results"]}, {none.id, empty.id})
        self.assertEqual(both.data["count"], 3)

    def test_duplicate_phone_reads_the_unique_user_phone(self):
        # Profile phones are ignored, so a shared profile phone is not a
        # duplicate; User.phone is unique, so nothing can be (issue #726).
        a = self._profile("a", phone="01711000010")
        b = self._profile("b", phone="01711000010")

        yes = self.client.get(f"{self.url}?duplicate_phone=true")
        no = self.client.get(f"{self.url}?duplicate_phone=false")

        self.assertEqual(yes.data["results"], [])
        self.assertEqual(
            {row["id"] for row in no.data["results"]}, {a.id, b.id})

    def test_blank_phones_are_not_duplicates_of_each_other(self):
        first_blank = self._profile("h", phone=None)
        second_blank = self._profile("i", phone="")

        resp = self.client.get(f"{self.url}?duplicate_phone=true")

        ids = {row["id"] for row in resp.data["results"]}
        self.assertNotIn(first_blank.id, ids)
        self.assertNotIn(second_blank.id, ids)

    def test_duplicate_email_true_is_empty_when_emails_are_unique(self):
        # `User` already enforces case-insensitive email uniqueness
        # (`unique_user_email_ci`), so two profiles can never legitimately
        # share an email through this API. This filter exists for legacy
        # data that predates that constraint; here it should simply find
        # nothing rather than error.
        self._profile("j", email="unique-one@example.com")
        self._profile("k", email="unique-two@example.com")

        resp = self.client.get(f"{self.url}?duplicate_email=true")

        self.assertEqual(resp.data["results"], [])

    def test_duplicate_email_false_returns_everyone_when_unique(self):
        first = self._profile("l", email="unique-three@example.com")
        second = self._profile("m", email="unique-four@example.com")

        resp = self.client.get(f"{self.url}?duplicate_email=false")

        ids = {row["id"] for row in resp.data["results"]}
        self.assertIn(first.id, ids)
        self.assertIn(second.id, ids)


class MigrateShippingPhoneToUserTestCase(TestCase):
    """`migrate_shipping_phone_to_user` (issue #737)."""

    def _customer(self, name, user_phone=None, profile_phone=None):
        user = User.objects.create_user(
            email=f"{name}@example.com", username=name,
            password="SecurePassword123!", phone=user_phone)
        profile = CustomerProfile.objects.create(
            user=user, phone=profile_phone, customer_type="WEBSITE")
        return user, profile

    def _address(self, profile, phone, address_type="SHIPPING", **extra):
        return CustomerAddress.objects.create(
            customer=profile, address_type=address_type, first_name="Rina",
            last_name="Akter", phone=phone, address_1="House 1",
            city="Dhaka", country="BD", **extra)

    def _run(self, *args):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("migrate_shipping_phone_to_user", *args, stdout=out)
        return out.getvalue()

    def test_fills_the_user_from_the_newest_shipping_address(self):
        user, profile = self._customer("amina", profile_phone="01799999999")
        self._address(profile, "01711000001")
        newest = self._address(profile, "+880 1711-000002")

        out = self._run()

        user.refresh_from_db()
        profile.refresh_from_db()
        newest.refresh_from_db()
        self.assertEqual(user.phone, "+8801711000002")
        self.assertEqual(profile.phone, "01799999999")
        self.assertEqual(newest.phone, "+880 1711-000002")
        self.assertIn("Updated 1 user(s)", out)

    def test_a_newest_unusable_phone_falls_back_to_an_older_one(self):
        user, profile = self._customer("older")
        self._address(profile, "01711000003")
        self._address(profile, "not a phone")

        self._run()

        user.refresh_from_db()
        self.assertEqual(user.phone, "+8801711000003")

    def test_billing_inactive_and_phoneless_addresses_are_ignored(self):
        user, profile = self._customer("ignored")
        self._address(profile, "01711000004", address_type="BILLING")
        self._address(profile, "01711000005", is_active=False)
        self._address(profile, "")

        out = self._run()

        user.refresh_from_db()
        self.assertIsNone(user.phone)
        self.assertIn("with a shipping address that has a phone: 0", out)
        self.assertIn("no_shipping_phone: 1", out)

    def test_report_lists_customers_with_no_usable_shipping_phone(self):
        import csv
        import os
        import tempfile
        self._customer("noaddr")
        _, billing = self._customer("billingonly")
        self._address(billing, "01711000020", address_type="BILLING")
        _, inactive = self._customer("inactiveonly")
        self._address(inactive, "01711000021", is_active=False)
        _, blank = self._customer("blankonly")
        self._address(blank, "")
        ok, ok_profile = self._customer("fine2")
        self._address(ok_profile, "01711000022")
        path = os.path.join(tempfile.mkdtemp(), "report.csv")

        self._run("--dry-run", "--report", path)

        with open(path, newline="", encoding="utf-8") as handle:
            rows = {r["email"]: r for r in csv.DictReader(handle)}
        self.assertEqual(
            set(rows),
            {"noaddr@example.com", "billingonly@example.com",
             "inactiveonly@example.com", "blankonly@example.com"})
        for row in rows.values():
            self.assertEqual(row["status"], "no_shipping_phone")
            self.assertEqual(row["new_phone"], "")

    def test_a_phone_is_never_overwritten(self):
        user, profile = self._customer("has-phone", user_phone="+8801711000006")
        self._address(profile, "01711000007")

        self._run()

        user.refresh_from_db()
        self.assertEqual(user.phone, "+8801711000006")

    def test_a_number_another_user_has_is_skipped(self):
        self._customer("owner", user_phone="+8801711000008")
        user, profile = self._customer("wants-it")
        self._address(profile, "01711000008")

        out = self._run()

        user.refresh_from_db()
        self.assertIsNone(user.phone)
        self.assertIn("taken_by_other_user: 1", out)

    def test_a_number_several_customers_claim_is_skipped(self):
        first, first_profile = self._customer("claim-a")
        second, second_profile = self._customer("claim-b")
        self._address(first_profile, "01711000009")
        self._address(second_profile, "01711000009")

        out = self._run()

        for user in (first, second):
            user.refresh_from_db()
            self.assertIsNone(user.phone)
        self.assertIn("claimed_by_several_customers: 2", out)

    def test_no_usable_phone_is_reported_invalid(self):
        user, profile = self._customer("bad")
        self._address(profile, "12345")

        out = self._run()

        user.refresh_from_db()
        self.assertIsNone(user.phone)
        self.assertIn("invalid: 1", out)

    def test_a_deleted_account_is_skipped(self):
        user, profile = self._customer("deleted")
        User.objects.filter(pk=user.pk).update(is_deleted=True)
        self._address(profile, "01711000010")

        self._run()

        user.refresh_from_db()
        self.assertIsNone(user.phone)

    def test_dry_run_writes_nothing_and_a_rerun_is_safe(self):
        user, profile = self._customer("dry")
        self._address(profile, "01711000011")

        out = self._run("--dry-run")
        user.refresh_from_db()
        self.assertIsNone(user.phone)
        self.assertIn("Dry run: 1 user(s) would get a phone", out)

        self._run()
        self._run()
        user.refresh_from_db()
        self.assertEqual(user.phone, "+8801711000011")
        self.assertIn("Updated 0 user(s)", self._run())

    def test_several_different_phones_are_counted_in_the_report(self):
        import csv
        import os
        import tempfile
        user, profile = self._customer("several")
        self._address(profile, "01711000012")
        self._address(profile, "01711000013")
        # Same number twice is one candidate.
        user2, profile2 = self._customer("same")
        self._address(profile2, "01711000014")
        self._address(profile2, "+8801711000014")
        path = os.path.join(tempfile.mkdtemp(), "report.csv")

        out = self._run("--dry-run", "--report", path, "--report-all")

        with open(path, newline="", encoding="utf-8") as handle:
            rows = {row["email"]: row for row in csv.DictReader(handle)}
        self.assertEqual(rows["several@example.com"]["candidates"], "2")
        self.assertEqual(
            rows["several@example.com"]["new_phone"], "+8801711000013")
        self.assertEqual(rows["same@example.com"]["candidates"], "1")
        self.assertIn("1 ready customer(s) had several different", out)

    def test_the_report_lists_only_skipped_rows_by_default(self):
        import csv
        import os
        import tempfile
        self._customer("owner2", user_phone="+8801711000015")
        taken, taken_profile = self._customer("taken")
        self._address(taken_profile, "01711000015")
        ok, ok_profile = self._customer("fine")
        self._address(ok_profile, "01711000016")
        path = os.path.join(tempfile.mkdtemp(), "report.csv")

        self._run("--dry-run", "--report", path)

        with open(path, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([r["email"] for r in rows], ["taken@example.com"])
        self.assertEqual(rows[0]["status"], "taken_by_other_user")


class MigrateProfilePhoneToUserTestCase(TestCase):
    """`migrate_profile_phone_to_user` (issue #671)."""

    def _customer(self, name, profile_phone, user_phone=None):
        user = User.objects.create_user(
            email=f"{name}@example.com", username=name,
            password="SecurePassword123!", phone=user_phone)
        profile = CustomerProfile.objects.create(
            user=user, phone=profile_phone, customer_type="WEBSITE")
        return user, profile

    def _run(self, *args):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        call_command("migrate_profile_phone_to_user", *args, stdout=out)
        return out.getvalue()

    def test_to_user_phone_converts_common_forms(self):
        from customer_api.services.profile_phone_migration import (
            to_user_phone,
        )
        for raw in ("01712345678", "+8801712345678", "8801712345678",
                    "+88 01712-345 678", "017 1234 5678"):
            with self.subTest(raw=raw):
                self.assertEqual(to_user_phone(raw), "+8801712345678")
        for raw in ("", None, "12345", "+91 9876543210", "abc",
                    "0171234567890"):
            with self.subTest(raw=raw):
                self.assertIsNone(to_user_phone(raw))

    def test_fills_the_user_and_keeps_the_profile_phone(self):
        user, profile = self._customer("amina", "01712345678")
        self._run()
        user.refresh_from_db()
        profile.refresh_from_db()
        self.assertEqual(user.phone, "+8801712345678")
        self.assertEqual(profile.phone, "01712345678")

    def test_dry_run_writes_nothing(self):
        user, _ = self._customer("amina", "01712345678")
        out = self._run("--dry-run")
        user.refresh_from_db()
        self.assertIsNone(user.phone)
        self.assertIn("Dry run: 1 user(s)", out)

    def test_never_overwrites_and_is_safe_to_run_again(self):
        user, _ = self._customer(
            "kept", "01712345678", user_phone="+8801722222222")
        same, _ = self._customer(
            "same", "01733333333", user_phone="+8801733333333")
        self._run()
        self._run()
        user.refresh_from_db()
        same.refresh_from_db()
        self.assertEqual(user.phone, "+8801722222222")
        self.assertEqual(same.phone, "+8801733333333")

    def test_skips_invalid_taken_and_twice_claimed(self):
        bad, _ = self._customer("bad", "12345")
        _, _ = self._customer("owner", "01800000000",
                              user_phone="+8801711111111")
        taken, _ = self._customer("taken", "01711111111")
        one, _ = self._customer("one", "01755555555")
        two, _ = self._customer("two", "+8801755555555")
        fine, _ = self._customer("fine", "01766666666")
        self._run()
        for user in (bad, taken, one, two, fine):
            user.refresh_from_db()
        self.assertIsNone(bad.phone)
        self.assertIsNone(taken.phone)
        self.assertIsNone(one.phone)
        self.assertIsNone(two.phone)
        self.assertEqual(fine.phone, "+8801766666666")

    def test_blank_profile_phone_is_ignored(self):
        user, _ = self._customer("blank", "")
        out = self._run()
        user.refresh_from_db()
        self.assertIsNone(user.phone)
        self.assertIn("Profiles with a phone: 0", out)

    def test_report_lists_the_skipped_rows(self):
        import csv
        import tempfile

        self._customer("bad", "12345")
        self._customer("fine", "01766666666")
        with tempfile.TemporaryDirectory() as folder:
            path = f"{folder}/report.csv"
            self._run("--dry-run", "--report", path)
            with open(path, newline="") as handle:
                rows = list(csv.DictReader(handle))
        self.assertEqual([r["status"] for r in rows], ["invalid"])
        self.assertEqual(rows[0]["email"], "bad@example.com")


class ConvertCustomerToStaffTestCase(TestCase):
    """`POST /api/v1/customers/{id}/convert-to-staff/` (issue #677)."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username="to-staff", email="to-staff@example.com",
            password="SecurePassword123!", phone="+8801711000001")
        self.profile = CustomerProfile.objects.create(
            user=self.user, phone="01711000001", customer_type="WEBSITE")
        self.url = f"/api/v1/customers/{self.profile.id}/convert-to-staff/"

    def _as(self, *codenames):
        admin = User.objects.create_user(
            username=f"admin-{'-'.join(codenames) or 'none'}",
            email=f"admin-{len(codenames)}@example.com")
        admin.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="customer_api",
            codename__in=codenames))
        self.client.force_authenticate(user=admin)

    def test_needs_the_dedicated_permission(self):
        # View/change rights on customers are not enough.
        self._as("view_customerprofile", "change_customerprofile")
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.user.refresh_from_db()
        self.assertEqual(self.user.role, "CUSTOMER")

    def test_anonymous_and_the_customer_themself_are_refused(self):
        resp = APIClient().post(self.url)
        self.assertIn(resp.status_code, (401, 403))
        self.client.force_authenticate(user=self.user)
        self.assertEqual(
            self.client.post(self.url).status_code,
            status.HTTP_403_FORBIDDEN)

    def test_converts_and_keeps_everything_else(self):
        self.user.groups.clear()
        self._as("convert_customer_to_staff")
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["role"], "STAFF")
        self.user.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.user.role, "STAFF")
        self.assertEqual(self.user.phone, "+8801711000001")
        self.assertTrue(self.user.check_password("SecurePassword123!"))
        self.assertEqual(self.user.groups.count(), 0)
        self.assertTrue(self.profile.is_active)
        self.assertEqual(self.profile.customer_type, "WEBSITE")

    def test_the_new_staff_member_appears_in_the_users_list(self):
        owner = User.objects.create_superuser(
            username="convert-owner", email="convert-owner@example.com",
            password="TestPass123!")
        self.client.force_authenticate(user=owner)

        def listed():
            rows = self.client.get("/api/v1/users/").data["results"]
            return {row["id"] for row in rows}

        self.assertNotIn(self.user.id, listed())
        self.assertEqual(
            self.client.post(self.url).status_code, status.HTTP_200_OK)
        self.assertIn(self.user.id, listed())

    def test_refuses_staff_owner_and_inactive_accounts(self):
        self._as("convert_customer_to_staff")
        for role in ("STAFF", "OWNER"):
            with self.subTest(role=role):
                self.user.role = role
                self.user.save()
                resp = self.client.post(self.url)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.user.role = "CUSTOMER"
        self.user.save()
        self.profile.is_active = False
        self.profile.save()
        self.assertEqual(
            self.client.post(self.url).status_code,
            status.HTTP_400_BAD_REQUEST)
        self.profile.is_active = True
        self.profile.save()
        self.user.is_active = False
        self.user.save()
        self.assertEqual(
            self.client.post(self.url).status_code,
            status.HTTP_400_BAD_REQUEST)

    def test_an_unknown_customer_is_a_404(self):
        self._as("convert_customer_to_staff")
        resp = self.client.post("/api/v1/customers/999999/convert-to-staff/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_customer_detail_returns_the_role(self):
        owner = User.objects.create_superuser(
            username="role-owner", email="role-owner@example.com",
            password="TestPass123!")
        self.client.force_authenticate(user=owner)
        resp = self.client.get(f"/api/v1/customers/{self.profile.id}/")
        self.assertEqual(resp.data["role"], "CUSTOMER")


class CustomerAccountPhoneTestCase(TestCase):
    """Customer endpoints show User.phone, else the profile phone (#675)."""

    url = "/api/v1/customers/"

    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_superuser(
            username="acct-owner@example.com",
            email="acct-owner@example.com",
            password="TestPass123!",
        )
        self.client.force_authenticate(user=self.owner)

    def _profile(self, name, *, user_phone=None, profile_phone=None):
        user = User.objects.create_user(
            username=name, email=f"{name}@example.com",
            password="TestPass123!", phone=user_phone)
        return CustomerProfile.objects.create(
            user=user, phone=profile_phone, customer_type="WEBSITE")

    def test_property_prefers_the_user_phone_then_the_profile(self):
        both = self._profile(
            "both", user_phone="+8801711000001", profile_phone="01722000002")
        only_profile = self._profile("old", profile_phone="01722000003")
        neither = self._profile("none")
        self.assertEqual(both.account_phone, "+8801711000001")
        self.assertEqual(only_profile.account_phone, "01722000003")
        self.assertIsNone(neither.account_phone)

    def test_list_and_detail_show_the_user_phone_only(self):
        both = self._profile(
            "both", user_phone="+8801711000001", profile_phone="01722000002")
        old = self._profile("old", profile_phone="01722000003")

        rows = {
            row["id"]: row["phone"]
            for row in self.client.get(self.url).data["results"]
        }
        self.assertEqual(rows[both.id], "+8801711000001")
        self.assertIsNone(rows[old.id])

        self.assertEqual(
            self.client.get(f"{self.url}{both.id}/").data["phone"],
            "+8801711000001")
        self.assertIsNone(
            self.client.get(f"{self.url}{old.id}/").data["phone"])

    def test_search_finds_a_customer_by_the_user_phone(self):
        both = self._profile(
            "both", user_phone="+8801711000001", profile_phone="01722000002")
        self._profile("other", profile_phone="01733000003")
        resp = self.client.get(f"{self.url}?search=%2B8801711000001")
        self.assertEqual(
            [row["id"] for row in resp.data["results"]], [both.id])
        # A phone that exists only on the profile is not searched.
        resp = self.client.get(f"{self.url}?search=01733000003")
        self.assertEqual(resp.data["results"], [])

    def test_order_customer_check_accepts_a_user_phone_only(self):
        from rest_framework import serializers
        from sale_api.serializers.sale import validate_customer_phone
        ok = self._profile("ok", user_phone="+8801711000001")
        none = self._profile("none")
        self.assertEqual(validate_customer_phone(ok), ok)
        with self.assertRaises(serializers.ValidationError):
            validate_customer_phone(none)


class CustomerSelfProfilePhoneTest(TestCase):
    """A customer editing their own profile cannot change the phone (#694)."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="own-profile", email="own-profile@example.com",
            password="TestPass123!", phone="+8801711000321", role="CUSTOMER")
        self.profile = CustomerProfile.objects.create(
            user=self.user, phone="+8801711000321", customer_type="WEBSITE")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_name_changes_but_phone_is_ignored(self):
        resp = self.client.patch(
            f"/api/v1/customers/{self.profile.id}/",
            {"first_name": "Renamed", "phone": "+8801711000999"},
            format="json")
        self.assertEqual(resp.status_code, 200)
        self.profile.refresh_from_db()
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Renamed")
        self.assertEqual(self.profile.phone, "+8801711000321")
        self.assertEqual(self.user.phone, "+8801711000321")


class SmsMarketingOptOutTest(TestCase):
    """Promotional SMS opt-out (issue #702)."""

    ME = "/api/v1/customers/me/sms-preferences/"

    def setUp(self):
        self.user = User.objects.create_user(
            username="opt-a", email="opt-a@example.com",
            password="TestPass123!", phone="+8801711000501", role="CUSTOMER")
        self.profile = CustomerProfile.objects.create(
            user=self.user, customer_type="WEBSITE")
        self.other_user = User.objects.create_user(
            username="opt-b", email="opt-b@example.com",
            password="TestPass123!", phone="+8801711000502", role="CUSTOMER")
        self.other = CustomerProfile.objects.create(
            user=self.other_user, customer_type="WEBSITE")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _staff(self, *codenames):
        staff = User.objects.create_user(
            username="opt-staff", email="opt-staff@example.com",
            password="TestPass123!", role="STAFF")
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="customer_api", codename__in=codenames))
        client = APIClient()
        client.force_authenticate(user=staff)
        return client

    def test_default_is_opted_in(self):
        resp = self.client.get(self.ME)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["sms_marketing_opt_out"])
        self.assertIsNone(resp.data["sms_marketing_changed_at"])

    def test_customer_opts_out_and_back_in(self):
        resp = self.client.patch(
            self.ME, {"sms_marketing_opt_out": True}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data["sms_marketing_opt_out"])
        self.assertEqual(resp.data["sms_marketing_changed_by"], "CUSTOMER")
        self.assertIsNotNone(resp.data["sms_marketing_changed_at"])
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.sms_marketing_opt_out)
        back = self.client.patch(
            self.ME, {"sms_marketing_opt_out": False}, format="json")
        self.assertFalse(back.data["sms_marketing_opt_out"])

    def test_the_same_value_changes_nothing(self):
        self.client.patch(
            self.ME, {"sms_marketing_opt_out": True}, format="json")
        self.profile.refresh_from_db()
        first = self.profile.sms_marketing_changed_at
        self.client.patch(
            self.ME, {"sms_marketing_opt_out": True}, format="json")
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.sms_marketing_changed_at, first)

    def test_only_the_own_profile_and_only_that_field(self):
        resp = self.client.patch(self.ME, {
            "sms_marketing_opt_out": True,
            "sms_marketing_changed_by": "STAFF",
            "notes": "x"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.profile.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.profile.sms_marketing_changed_by, "CUSTOMER")
        self.assertEqual(self.profile.notes, "")
        self.assertFalse(self.other.sms_marketing_opt_out)

    def test_requires_authentication_and_a_profile(self):
        self.assertIn(APIClient().get(self.ME).status_code, (401, 403))
        no_profile = User.objects.create_user(
            username="opt-none", email="opt-none@example.com",
            password="TestPass123!")
        client = APIClient()
        client.force_authenticate(user=no_profile)
        self.assertEqual(client.get(self.ME).status_code, 404)

    def test_put_and_delete_are_not_allowed(self):
        self.assertEqual(self.client.put(
            self.ME, {"sms_marketing_opt_out": True},
            format="json").status_code, 405)
        self.assertEqual(self.client.delete(self.ME).status_code, 405)

    def test_staff_can_set_it_with_change_permission(self):
        staff = self._staff("change_customerprofile")
        resp = staff.patch(
            f"/api/v1/customers/{self.profile.id}/",
            {"sms_marketing_opt_out": True}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.sms_marketing_opt_out)
        self.assertEqual(self.profile.sms_marketing_changed_by, "STAFF")

    def test_staff_without_permission_cannot_set_another_customers(self):
        staff = self._staff("view_customerprofile")
        resp = staff.patch(
            f"/api/v1/customers/{self.profile.id}/",
            {"sms_marketing_opt_out": True}, format="json")
        self.assertEqual(resp.status_code, 403)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.sms_marketing_opt_out)

    def test_a_customer_cannot_use_the_staff_update_for_it(self):
        resp = self.client.patch(
            f"/api/v1/customers/{self.profile.id}/",
            {"sms_marketing_opt_out": True}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.sms_marketing_opt_out)

    def test_detail_returns_it_and_list_filters_by_it(self):
        self.client.patch(
            self.ME, {"sms_marketing_opt_out": True}, format="json")
        staff = self._staff("view_customerprofile")
        detail = staff.get(f"/api/v1/customers/{self.profile.id}/")
        self.assertTrue(detail.data["sms_marketing_opt_out"])
        self.assertEqual(
            detail.data["sms_marketing_changed_by"], "CUSTOMER")
        listing = staff.get("/api/v1/customers/?sms_marketing_opt_out=true")
        rows = listing.data["results"] if "results" in listing.data \
            else listing.data["data"]["results"]
        self.assertEqual([row["id"] for row in rows], [self.profile.id])

    def test_the_service_rejects_an_unknown_source(self):
        from customer_api.services import set_sms_marketing_opt_out
        with self.assertRaises(ValueError):
            set_sms_marketing_opt_out(self.profile, True, "ROBOT")


class CustomerVerificationAPITestCase(TestCase):
    """GET /api/v1/customers/{id}/verification/"""

    def setUp(self):
        from email_api.models import EmailVerification
        from sms_api.models import PhoneVerification

        self.EmailVerification = EmailVerification
        self.PhoneVerification = PhoneVerification
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="verif-staff",
            email="verif-staff@example.com",
            password="pass12345",
        )
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename="view_customerprofile",
            content_type__app_label="customer_api",
        ))
        self.user = User.objects.create_user(
            username="verif-buyer",
            email="verif-buyer@example.com",
            password="pass12345",
            phone="+8801712345678",
        )
        self.customer = CustomerProfile.objects.create(
            user=self.user, customer_type="WEBSITE"
        )
        self.url = f"/api/v1/customers/{self.customer.id}/verification/"

    def verify_email(self):
        self.EmailVerification.objects.create(
            user=self.user, email=self.user.email, token_hash="t" * 64,
            expires_at=timezone.now() + timedelta(days=1),
            verified_at=timezone.now(),
        )

    def verify_phone(self, phone=None):
        self.PhoneVerification.objects.create(
            user=self.user, phone=phone or self.user.phone,
            code_hash="c" * 64,
            expires_at=timezone.now() + timedelta(minutes=10),
            verified_at=timezone.now(),
        )

    def get(self):
        self.client.force_authenticate(self.staff)
        return self.client.get(self.url)

    def test_nothing_verified(self):
        resp = self.get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.json(), {
            "customer_id": self.customer.id,
            "email_verified": False,
            "phone_verified": False,
        })

    def test_each_flag_is_independent(self):
        self.verify_email()
        data = self.get().json()
        self.assertTrue(data["email_verified"])
        self.assertFalse(data["phone_verified"])
        self.verify_phone()
        data = self.get().json()
        self.assertTrue(data["email_verified"])
        self.assertTrue(data["phone_verified"])

    def test_unverified_record_does_not_count(self):
        self.EmailVerification.objects.create(
            user=self.user, token_hash="u" * 64,
            expires_at=timezone.now() + timedelta(days=1),
        )
        self.PhoneVerification.objects.create(
            user=self.user, phone=self.user.phone, code_hash="c" * 64,
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        data = self.get().json()
        self.assertFalse(data["email_verified"])
        self.assertFalse(data["phone_verified"])

    def test_changed_phone_is_unverified_again(self):
        self.verify_phone("+8801711111111")
        self.assertFalse(self.get().json()["phone_verified"])

    def test_changed_email_is_unverified_again(self):
        # Issue #779: a record counts only for the address it verified.
        self.verify_email()
        self.assertTrue(self.get().json()["email_verified"])
        User.objects.filter(pk=self.user.pk).update(
            email="new-address@example.com")
        self.assertFalse(self.get().json()["email_verified"])
        self.client.force_authenticate(self.user)
        self.assertFalse(
            self.client.get("/api/v1/users/me/").json()["email_verified"])

    def test_email_match_ignores_case(self):
        self.verify_email()
        User.objects.filter(pk=self.user.pk).update(
            email="Verif-Buyer@Example.com")
        self.assertTrue(self.get().json()["email_verified"])

    def test_no_email_or_phone_is_false(self):
        self.verify_email()
        self.verify_phone()
        User.objects.filter(pk=self.user.pk).update(email="", phone=None)
        data = self.get().json()
        self.assertFalse(data["email_verified"])
        self.assertFalse(data["phone_verified"])

    def test_uses_one_query_for_the_data(self):
        self.client.force_authenticate(self.staff)
        self.client.get(self.url)  # warm up permission lookups
        with self.assertNumQueries(1):
            from customer_api.services import get_customer_verification
            get_customer_verification(self.customer.id)

    def test_unknown_customer_is_404(self):
        self.client.force_authenticate(self.staff)
        self.assertEqual(
            self.client.get("/api/v1/customers/999999/verification/")
            .status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(
            self.client.get("/api/v1/customers/abc/verification/")
            .status_code, status.HTTP_404_NOT_FOUND)

    def test_needs_view_permission(self):
        self.client.force_authenticate(self.user)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_403_FORBIDDEN)
        self.client.force_authenticate(None)
        self.assertEqual(
            self.client.get(self.url).status_code,
            status.HTTP_401_UNAUTHORIZED)


class CustomerVerifiedFilterTestCase(TestCase):
    """GET /api/v1/customers/?phone_verified=&email_verified="""

    def setUp(self):
        from email_api.models import EmailVerification
        from sms_api.models import PhoneVerification

        self.client = APIClient()
        staff = User.objects.create_user(
            username="vf-staff", email="vf-staff@example.com",
            password="pass12345",
        )
        staff.user_permissions.add(*Permission.objects.filter(
            codename="view_customerprofile",
            content_type__app_label="customer_api",
        ))
        self.client.force_authenticate(staff)
        soon = timezone.now() + timedelta(days=1)

        def make(name, phone, email, email_ok, phone_ok):
            user = User.objects.create_user(
                username=name, email=email, password="pass12345",
                phone=phone,
            )
            profile = CustomerProfile.objects.create(
                user=user, customer_type="WEBSITE")
            if email_ok:
                EmailVerification.objects.create(
                    user=user, email=email, token_hash=name.ljust(64, "e"),
                    expires_at=soon, verified_at=timezone.now())
            if phone_ok:
                PhoneVerification.objects.create(
                    user=user, phone=phone, code_hash="c" * 64,
                    expires_at=soon, verified_at=timezone.now())
            return profile.id

        self.both = make("vf-both", "+8801711000001", "b@example.com",
                         True, True)
        self.email_only = make("vf-email", "+8801711000002",
                               "e@example.com", True, False)
        self.phone_only = make("vf-phone", "+8801711000003",
                               "p@example.com", False, True)
        self.none = make("vf-none", "+8801711000004", "n@example.com",
                         False, False)
        self.no_contact = make("vf-empty", None, "x@example.com", True,
                               False)
        User.objects.filter(username="vf-empty").update(email="")

    def ids(self, query):
        resp = self.client.get(f"/api/v1/customers/?{query}")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        rows = data["results"] if isinstance(data, dict) else data
        return {row["id"] for row in rows}

    def test_phone_verified_true_and_false(self):
        self.assertEqual(
            self.ids("phone_verified=true"), {self.both, self.phone_only})
        self.assertEqual(
            self.ids("phone_verified=false"),
            {self.email_only, self.none, self.no_contact})

    def test_email_verified_true_and_false(self):
        self.assertEqual(
            self.ids("email_verified=true"), {self.both, self.email_only})
        self.assertEqual(
            self.ids("email_verified=false"),
            {self.phone_only, self.none, self.no_contact})

    def test_filters_combine(self):
        self.assertEqual(
            self.ids("phone_verified=true&email_verified=false"),
            {self.phone_only})

    def test_changed_email_is_not_verified(self):
        User.objects.filter(username="vf-both").update(
            email="changed-vf@example.com")
        self.assertNotIn(self.both, self.ids("email_verified=true"))
        self.assertIn(self.both, self.ids("email_verified=false"))

    def test_changed_phone_is_not_verified(self):
        User.objects.filter(username="vf-both").update(
            phone="+8801799999999")
        self.assertNotIn(self.both, self.ids("phone_verified=true"))


class CustomerRegistrationDateTestCase(TestCase):
    """The registration date is `User.date_joined` (issue #795)."""

    def setUp(self):
        self.client = APIClient()
        staff = User.objects.create_user(
            username="rd-staff", email="rd-staff@example.com",
            password="pass12345")
        staff.user_permissions.add(Permission.objects.get(
            codename="view_customerprofile",
            content_type__app_label="customer_api"))
        self.client.force_authenticate(staff)

    def customer(self, name, joined_days_ago):
        user = User.objects.create_user(
            username=name, email=f"{name}@example.com",
            password="pass12345")
        profile = CustomerProfile.objects.create(
            user=user, customer_type="WEBSITE")
        # An imported customer: the account is backdated, the profile row
        # keeps the import time (now).
        User.objects.filter(pk=user.pk).update(
            date_joined=timezone.now() - timedelta(days=joined_days_ago))
        return profile

    def test_list_and_detail_return_the_account_date_joined(self):
        profile = self.customer("rd-old", 400)
        user = User.objects.get(pk=profile.user_id)
        resp = self.client.get(f"/api/v1/customers/{profile.pk}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(
            parse_datetime(resp.data["date_joined"]), user.date_joined)
        self.assertNotEqual(
            parse_datetime(resp.data["date_joined"]),
            parse_datetime(resp.data["created_at"]))

        resp = self.client.get("/api/v1/customers/")
        row = next(r for r in resp.data["results"] if r["id"] == profile.pk)
        self.assertEqual(
            parse_datetime(row["date_joined"]), user.date_joined)

    def test_list_is_newest_registered_first_by_default(self):
        old = self.customer("rd-a-old", 400)
        new = self.customer("rd-b-new", 2)
        mid = self.customer("rd-c-mid", 90)
        resp = self.client.get("/api/v1/customers/")
        ids = [r["id"] for r in resp.data["results"]]
        self.assertEqual(ids, [new.pk, mid.pk, old.pk])

    def test_list_can_order_by_date_joined(self):
        old = self.customer("rd-a-old", 400)
        new = self.customer("rd-b-new", 2)
        resp = self.client.get("/api/v1/customers/?ordering=user__date_joined")
        ids = [r["id"] for r in resp.data["results"]]
        self.assertEqual(ids, [old.pk, new.pk])


class MonthlySignupReportTests(TestCase):
    """GET /api/v1/customers/reports/monthly-signups/ and its service."""

    URL = "/api/v1/customers/reports/monthly-signups/"

    def _signup(self, name, joined, **profile):
        user = User.objects.create_user(
            username=f"{name}@example.com",
            email=f"{name}@example.com",
            password="TestPass123!",
        )
        CustomerProfile.objects.create(
            user=user, customer_type="WEBSITE", **profile
        )
        User.objects.filter(pk=user.pk).update(date_joined=joined)

    def _at(self, year, month, day):
        return timezone.make_aware(
            timezone.datetime(year, month, day, 12, 0))

    def test_twelve_months_zero_filled_oldest_first(self):
        today = date(2026, 12, 20)
        self._signup("a", self._at(2026, 12, 1))
        self._signup("b", self._at(2026, 12, 19))
        self._signup("c", self._at(2026, 1, 31))
        self._signup("old", self._at(2025, 12, 31))  # before the window
        self._signup("gone", self._at(2026, 12, 5), is_active=False)

        report = get_monthly_signup_report(today=today)

        trend = report["monthly_trend"]
        self.assertEqual(len(trend), 12)
        self.assertEqual(trend[0], {"month": "2026-01", "count": 1})
        self.assertEqual(trend[-1], {"month": "2026-12", "count": 2})
        self.assertEqual(
            sum(row["count"] for row in trend[1:-1]), 0)
        self.assertEqual(report["period"]["start_date"], date(2026, 1, 1))
        self.assertEqual(report["period"]["end_date"], today)

    def test_window_crosses_a_year_boundary(self):
        report = get_monthly_signup_report(today=date(2026, 2, 10))
        months = [row["month"] for row in report["monthly_trend"]]
        self.assertEqual(months[0], "2025-03")
        self.assertEqual(months[-1], "2026-02")

    def test_endpoint_requires_view_permission(self):
        client = APIClient()
        self.assertEqual(
            client.get(self.URL).status_code, status.HTTP_401_UNAUTHORIZED)
        user = User.objects.create_user(
            username="nop@example.com", email="nop@example.com",
            password="TestPass123!")
        client.force_authenticate(user=user)
        self.assertEqual(
            client.get(self.URL).status_code, status.HTTP_403_FORBIDDEN)
        user.user_permissions.add(
            Permission.objects.get(codename="view_customerprofile"))
        user = User.objects.get(pk=user.pk)
        client.force_authenticate(user=user)
        resp = client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["data"]["monthly_trend"]), 12)
