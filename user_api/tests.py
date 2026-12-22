from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.contrib.auth.models import Group, Permission
from rest_framework.test import APIClient
from rest_framework import status
from user_api.models import User
from customer_api.models import CustomerProfile


class CustomerSignupAPITestCase(TestCase):
    """Test cases for customer registration API."""

    def setUp(self):
        """Set up test client."""
        self.client = APIClient()
        self.signup_url = '/auth/register/'

    def test_successful_signup(self):
        """Test successful customer registration."""
        data = {
            'email': 'newcustomer@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'John',
            'last_name': 'Doe',
            'middle_name': 'Michael',
            'phone': '1234567890',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('data', response.json())
        self.assertIn('refresh', response.json()['data'])
        self.assertIn('access', response.json()['data'])
        self.assertEqual(response.json()['data']['email'],
                         'newcustomer@example.com')
        self.assertEqual(response.json()['data']['customer_type'], 'WEBSITE')

        # Verify User was created
        user = User.objects.get(email='newcustomer@example.com')
        self.assertEqual(user.first_name, 'John')
        self.assertEqual(user.last_name, 'Doe')
        self.assertEqual(user.middle_name, 'Michael')
        self.assertEqual(user.role, 'CUSTOMER')

        # Verify CustomerProfile was created
        profile = CustomerProfile.objects.get(user=user)
        self.assertEqual(profile.phone, '1234567890')
        self.assertEqual(profile.customer_type, 'WEBSITE')

    def test_signup_with_minimal_data(self):
        """Test signup with only required fields."""
        data = {
            'email': 'minimal@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'Jane',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email='minimal@example.com')
        self.assertEqual(user.first_name, 'Jane')

    def test_password_mismatch(self):
        """Test signup with mismatched passwords."""
        data = {
            'email': 'mismatch@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'DifferentPassword123!',
            'first_name': 'John',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('confirm_password', response.json())

    def test_duplicate_email(self):
        """Test signup with duplicate email."""
        # Create an existing user
        User.objects.create_user(
            email='existing@example.com',
            username='existing@example.com',
            password='Password123!',
        )

        data = {
            'email': 'existing@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'John',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('email', response.json())

    def test_weak_password(self):
        """Test signup with weak password."""
        data = {
            'email': 'weak@example.com',
            'password': '123',  # Too weak
            'confirm_password': '123',
            'first_name': 'John',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_email(self):
        """Test signup without email."""
        data = {
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'John',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_password(self):
        """Test signup without password."""
        data = {
            'email': 'nopass@example.com',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'John',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_first_name(self):
        """Test signup without first_name."""
        data = {
            'email': 'nofirstname@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_email_format(self):
        """Test signup with invalid email format."""
        data = {
            'email': 'invalid-email',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'John',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_atomicity_on_failure(self):
        """Test that User is not created if CustomerProfile creation fails."""
        # This is a general atomicity test to ensure rollback
        initial_user_count = User.objects.count()

        # Send invalid request
        data = {
            'email': 'atomicity@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'MismatchPassword123!',
            'first_name': 'John',
        }

        response = self.client.post(self.signup_url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Ensure no user was created
        self.assertEqual(User.objects.count(), initial_user_count)


class UserProfileAPITestCase(TestCase):
    """Test cases for user profile / me API."""

    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            email='admin@example.com',
            username='admin',
            password='SecurePassword123!',
            first_name='Admin',
            last_name='User',
            is_superuser=True,
        )
        self.group = Group.objects.create(name='Content Manager')
        content_type = ContentType.objects.get_for_model(User)
        group_permission, _ = Permission.objects.get_or_create(
            codename='view_user',
            content_type=content_type,
            defaults={'name': 'Can view user'},
        )
        user_permission, _ = Permission.objects.get_or_create(
            codename='change_user',
            content_type=content_type,
            defaults={'name': 'Can change user'},
        )
        self.group.permissions.add(group_permission)
        self.user.groups.add(self.group)
        self.user.user_permissions.add(user_permission)
        self.user.save()

    def test_user_profile_includes_groups_and_permissions(self):
        self.client.force_authenticate(user=self.user)

        response = self.client.get('/api/users/me/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.user.id)
        self.assertEqual(response.data['full_name'], 'Admin User')
        self.assertEqual(response.data['email'], 'admin@example.com')
        self.assertEqual(response.data['username'], 'admin')
        self.assertTrue(response.data['is_superadmin'])

        self.assertIn('groups', response.data)
        self.assertIsInstance(response.data['groups'], list)
        self.assertEqual(response.data['groups'][0]['id'], self.group.id)
        self.assertEqual(response.data['groups'][0]['name'], 'Content Manager')

        self.assertIn('permissions', response.data)
        self.assertIsInstance(response.data['permissions'], list)
        self.assertIn('user_api.view_user', response.data['permissions'])
        self.assertIn('user_api.change_user', response.data['permissions'])


class SignupPhoneRequiredTestCase(TestCase):
    """Signup needs a valid phone (issue #630)."""

    url = '/api/v1/auth/register/'

    def _payload(self, **overrides):
        data = {
            'email': 'phone-signup@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'Phone',
        }
        data.update(overrides)
        return data

    def test_signup_without_phone_is_refused(self):
        response = APIClient().post(self.url, self._payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(
            User.objects.filter(email='phone-signup@example.com').exists())

    def test_signup_with_invalid_phone_is_refused(self):
        response = APIClient().post(
            self.url, self._payload(phone='call me'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_signup_stores_normalised_phone(self):
        response = APIClient().post(
            self.url, self._payload(phone='+880 1711-000 000'),
            format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        profile = CustomerProfile.objects.get(
            user__email='phone-signup@example.com')
        self.assertEqual(profile.phone, '+8801711000000')


class UserPhoneTestCase(TestCase):
    """User.phone: +88 and 11 digits, unique, optional (issue #669)."""

    url = '/api/v1/auth/register/'

    def _signup(self, phone, email='user-phone@example.com'):
        return APIClient().post(self.url, {
            'email': email,
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!',
            'first_name': 'Phone',
            'phone': phone,
        }, format='json')

    def _user(self, username, phone=None):
        return User.objects.create_user(
            email=f'{username}@example.com', username=username,
            password='SecurePassword123!', phone=phone)

    def test_signup_stores_the_phone_on_the_user_and_the_profile(self):
        response = self._signup('+88 01711-000000')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(email='user-phone@example.com')
        self.assertEqual(user.phone, '+8801711000000')
        self.assertEqual(user.customer_profile.phone, '+8801711000000')
        self.assertEqual(response.data['data']['phone'], '+8801711000000')

    def test_signup_refuses_a_wrong_format(self):
        for bad in ('01711000000', '+8801711', '+880171100000012',
                    '+91 9876543210', '+88017110000AB'):
            with self.subTest(phone=bad):
                response = self._signup(bad)
                self.assertEqual(
                    response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn('phone', response.data['errors'])
        self.assertFalse(
            User.objects.filter(email='user-phone@example.com').exists())

    def test_signup_refuses_a_phone_another_user_has(self):
        self._user('first', phone='+8801711000000')
        response = self._signup('+8801711000000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('phone', response.data['errors'])

    def test_phone_is_optional_and_blank_is_stored_as_none(self):
        one = self._user('one', phone='')
        two = self._user('two')
        three = self._user('three', phone='   ')
        for user in (one, two, three):
            user.refresh_from_db()
            self.assertIsNone(user.phone)

    def test_the_database_refuses_a_duplicate_phone(self):
        from django.db import IntegrityError, transaction
        self._user('first', phone='+8801711000000')
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._user('second', phone='+8801711000000')

    def test_update_serializer_checks_format_and_uniqueness(self):
        from user_api.serializers.user import UserUpdateSerializer
        mine = self._user('mine', phone='+8801711000000')
        self._user('other', phone='+8801722000000')

        def check(phone):
            serializer = UserUpdateSerializer(
                mine, data={'phone': phone}, partial=True)
            return serializer.is_valid(), serializer

        valid, serializer = check('+8801711000000')  # keeps its own
        self.assertTrue(valid, serializer.errors)
        valid, serializer = check('+8801722000000')  # someone else's
        self.assertFalse(valid)
        self.assertIn('phone', serializer.errors)
        valid, serializer = check('017')
        self.assertFalse(valid)
        valid, serializer = check('')  # clearing is allowed
        self.assertTrue(valid, serializer.errors)
        self.assertIsNone(serializer.validated_data['phone'])


class UserPhoneModelValidationTestCase(TestCase):
    """User.phone is format-checked outside the serializers (issue #865)."""

    def _user(self, phone):
        return User(username='model-phone', email='model-phone@example.com',
                    password='x', phone=phone)

    def test_full_clean_refuses_a_value_outside_the_stored_form(self):
        from django.core.exceptions import ValidationError
        for bad in ('call me', '01711000000', '+88017110000'):
            with self.assertRaises(ValidationError) as ctx:
                self._user(bad).full_clean()
            self.assertIn('phone', ctx.exception.message_dict)

    def test_full_clean_accepts_the_stored_form_and_a_blank(self):
        for good in ('+8801711000000', '', None):
            self._user(good).full_clean()

    @override_settings(USER_PHONE_PATTERN=r'^\+1\d{10}$')
    def test_the_deployment_pattern_is_used(self):
        from django.core.exceptions import ValidationError
        self._user('+12025550123').full_clean()
        with self.assertRaises(ValidationError):
            self._user('+8801711000000').full_clean()

    def test_the_staff_serializers_still_accept_separators(self):
        from user_api.serializers.user import (
            UserCreateSerializer,
            UserProfileSerializer,
            UserUpdateSerializer,
        )
        user = User.objects.create_user(
            email='sep@example.com', username='sep', password='x')
        serializer = UserProfileSerializer(
            user, data={'phone': '+88 01711-000001'}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(
            serializer.validated_data['phone'], '+8801711000001')
        for cls in (UserUpdateSerializer,):
            other = cls(user, data={'phone': '+88 01711-000002'},
                        partial=True)
            self.assertTrue(other.is_valid(), other.errors)
        create = UserCreateSerializer(data={
            'email': 'new-sep@example.com', 'username': 'new-sep',
            'phone': '+88 01711-000003', 'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!'})
        self.assertTrue(create.is_valid(), create.errors)
        bad = UserProfileSerializer(
            user, data={'phone': 'call me'}, partial=True)
        self.assertFalse(bad.is_valid())

    def test_the_admin_form_enforces_it(self):
        from django.contrib import admin
        from django.test import RequestFactory
        model_admin = admin.site._registry[User]
        request = RequestFactory().get('/')
        request.user = User.objects.create_superuser(
            email='root@example.com', password='x', username='root')
        form_class = model_admin.get_form(request)
        data = {'username': 'admin-phone', 'email': 'a-p@example.com',
                'phone': 'call me', 'role': 'CUSTOMER', 'password': 'x',
                'date_joined': '2026-12-01 10:00:00'}
        form = form_class(data)
        self.assertFalse(form.is_valid())
        self.assertIn('phone', form.errors)
        data['phone'] = '+8801711000001'
        self.assertNotIn('phone', form_class(data).errors)


class RoleDeleteAPITestCase(TestCase):
    """Test cases for DELETE /api/v1/roles/{id}/."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email='roles-admin@example.com',
            username='roles-admin',
            password='SecurePassword123!',
            is_superuser=True,
            is_staff=True,
        )
        self.client.force_authenticate(user=self.admin)
        self.role = Group.objects.create(name='Content Manager')

    def _detail_url(self, role):
        return f'/api/v1/roles/{role.id}/'

    def test_delete_succeeds_for_an_unassigned_role(self):
        response = self.client.delete(self._detail_url(self.role))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Group.objects.filter(id=self.role.id).exists())

    def test_delete_is_blocked_while_a_user_holds_the_role(self):
        self.admin.groups.add(self.role)

        response = self.client.delete(self._detail_url(self.role))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(Group.objects.filter(id=self.role.id).exists())
        self.assertEqual(
            response.data['message'],
            'This role is assigned to one or more users and cannot be '
            'deleted.',
        )

    def test_delete_succeeds_once_the_last_user_is_removed(self):
        self.admin.groups.add(self.role)
        self.admin.groups.remove(self.role)

        response = self.client.delete(self._detail_url(self.role))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Group.objects.filter(id=self.role.id).exists())


class UserRoleFilterAPITestCase(TestCase):
    """Test cases for GET /api/v1/users/?role={id}."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email='filter-admin@example.com',
            username='filter-admin',
            password='SecurePassword123!',
            is_superuser=True,
            is_staff=True,
        )
        self.client.force_authenticate(user=self.admin)

        self.catalog_role = Group.objects.create(name='Catalog Lead')
        self.support_role = Group.objects.create(name='Support Desk')

        self.catalog_staff = User.objects.create_user(
            email='catalog@example.com',
            username='catalog-staff',
            password='SecurePassword123!',
            role='STAFF',
            is_staff=True,
        )
        self.catalog_staff.groups.add(self.catalog_role)

        self.support_staff = User.objects.create_user(
            email='support@example.com',
            username='support-staff',
            password='SecurePassword123!',
            role='STAFF',
            is_staff=True,
        )
        self.support_staff.groups.add(self.support_role)

    def test_filtering_by_role_returns_only_its_members(self):
        response = self.client.get(
            '/api/v1/users/', {'role': self.catalog_role.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = {item['id'] for item in response.data['results']}
        self.assertEqual(returned_ids, {self.catalog_staff.id})

    def test_omitting_role_returns_every_user(self):
        response = self.client.get('/api/v1/users/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = {item['id'] for item in response.data['results']}
        self.assertIn(self.catalog_staff.id, returned_ids)
        self.assertIn(self.support_staff.id, returned_ids)

    def test_filtering_by_a_role_with_no_members_returns_empty(self):
        empty_role = Group.objects.create(name='Unused Role')

        response = self.client.get(
            '/api/v1/users/', {'role': empty_role.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['results'], [])


class UserDuplicateEmailFilterAPITestCase(TestCase):
    """Test cases for GET /api/v1/users/?duplicate_email={bool}."""

    url = '/api/v1/users/'

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email='dup-admin@example.com',
            username='dup-admin',
            password='SecurePassword123!',
            is_superuser=True,
            is_staff=True,
        )
        self.client.force_authenticate(user=self.admin)

    def _staff(self, username, *, email=None):
        return User.objects.create_user(
            email=email or f'{username}@example.com',
            username=username,
            password='SecurePassword123!',
            role='STAFF',
            is_staff=True,
        )

    def test_duplicate_email_true_is_empty_when_emails_are_unique(self):
        # `User` already enforces case-insensitive email uniqueness
        # (`unique_user_email_ci`), so two users can never legitimately
        # share an email through this API. This filter exists for legacy
        # data that predates that constraint; here it should simply find
        # nothing rather than error.
        self._staff('dup-staff-a', email='unique-staff-one@example.com')
        self._staff('dup-staff-b', email='unique-staff-two@example.com')

        response = self.client.get(f'{self.url}?duplicate_email=true')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['results'], [])

    def test_duplicate_email_false_returns_everyone_when_unique(self):
        first = self._staff(
            'dup-staff-c', email='unique-staff-three@example.com')
        second = self._staff(
            'dup-staff-d', email='unique-staff-four@example.com')

        response = self.client.get(f'{self.url}?duplicate_email=false')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = {row['id'] for row in response.data['results']}
        self.assertIn(first.id, ids)
        self.assertIn(second.id, ids)

    def test_blank_email_is_not_a_duplicate_and_is_kept_in_false_results(self):
        blank = self._staff('dup-staff-e', email='')

        response = self.client.get(f'{self.url}?duplicate_email=true')
        ids = {row['id'] for row in response.data['results']}
        self.assertNotIn(blank.id, ids)

        response = self.client.get(f'{self.url}?duplicate_email=false')
        ids = {row['id'] for row in response.data['results']}
        self.assertIn(blank.id, ids)


class SelfProfileUpdateTest(TestCase):
    """`PATCH /api/v1/users/me/` changes the name and username only (#694)."""

    URL = "/api/v1/users/me/"

    def setUp(self):
        self.user = User.objects.create_user(
            username="self-edit@example.com", email="self-edit@example.com",
            password="TestPass123!", first_name="Old", phone="+8801711000555",
            role="CUSTOMER")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_name_and_username_can_be_changed(self):
        resp = self.client.patch(self.URL, {
            "first_name": "New", "middle_name": "M", "last_name": "Name",
            "username": "new-name"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(
            (self.user.first_name, self.user.middle_name,
             self.user.last_name, self.user.username),
            ("New", "M", "Name", "new-name"))
        # The response is still the full profile.
        self.assertEqual(resp.data["email"], "self-edit@example.com")
        self.assertIn("phone_verified", resp.data)

    def test_email_and_phone_are_ignored(self):
        resp = self.client.patch(self.URL, {
            "first_name": "New", "email": "changed@example.com",
            "phone": "+8801711000666"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "New")
        self.assertEqual(self.user.email, "self-edit@example.com")
        self.assertEqual(self.user.phone, "+8801711000555")

    def test_role_and_groups_cannot_be_self_assigned(self):
        group = Group.objects.create(name="self-edit-group")
        group.permissions.add(Permission.objects.get(codename="view_sale"))
        self.assertEqual(self.client.get("/api/v1/sales/").status_code, 403)
        resp = self.client.patch(
            self.URL, {"role": "OWNER", "groups": [group.id]}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.role, "CUSTOMER")
        self.assertFalse(self.user.groups.exists())
        again = APIClient()
        again.force_authenticate(user=User.objects.get(pk=self.user.pk))
        self.assertEqual(again.get("/api/v1/sales/").status_code, 403)

    def test_put_is_restricted_the_same_way(self):
        resp = self.client.put(
            self.URL, {"email": "changed@example.com"}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "self-edit@example.com")

    def test_a_taken_username_is_refused(self):
        User.objects.create_user(
            username="taken", email="taken@example.com",
            password="TestPass123!")
        resp = self.client.patch(
            self.URL, {"username": "taken"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_requires_authentication(self):
        resp = APIClient().patch(self.URL, {"first_name": "X"}, format="json")
        self.assertIn(resp.status_code, (401, 403))

    def test_reading_the_profile_is_unchanged(self):
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["phone"], "+8801711000555")


class AddEmailPhoneWhenEmptyTest(TestCase):
    """Email or phone can be added while empty, never changed (#696)."""

    URL = "/api/v1/users/me/"

    def _user(self, email=None, phone=None, name="u"):
        user = User(username=f"add-{name}", email=email, phone=phone,
                    role="CUSTOMER")
        user.set_unusable_password()
        user.save()
        return user

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def test_a_phone_can_be_added_when_empty(self):
        user = self._user(email="has-email@example.com")
        resp = self._client(user).patch(
            self.URL, {"phone": "+8801711000001"}, format="json")
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.phone, "+8801711000001")
        self.assertEqual(user.email, "has-email@example.com")
        self.assertFalse(resp.data["phone_verified"])

    def test_an_email_can_be_added_when_empty_and_is_lowercased(self):
        user = self._user(phone="+8801711000002")
        resp = self._client(user).patch(
            self.URL, {"email": "  New.Mail@Example.COM "}, format="json")
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.email, "new.mail@example.com")
        self.assertEqual(user.phone, "+8801711000002")
        self.assertFalse(resp.data["email_verified"])

    def test_both_can_be_added_together_with_a_name(self):
        user = self._user()
        resp = self._client(user).patch(self.URL, {
            "first_name": "Added", "email": "both@example.com",
            "phone": "+8801711000003"}, format="json")
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(
            (user.first_name, user.email, user.phone),
            ("Added", "both@example.com", "+8801711000003"))

    def test_a_value_already_set_is_ignored_even_if_invalid(self):
        user = self._user(email="set@example.com", phone="+8801711000004")
        resp = self._client(user).patch(self.URL, {
            "first_name": "Kept", "email": "not-an-email",
            "phone": "12"}, format="json")
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Kept")
        self.assertEqual(user.email, "set@example.com")
        self.assertEqual(user.phone, "+8801711000004")

    def test_blank_values_change_nothing(self):
        user = self._user()
        resp = self._client(user).patch(
            self.URL, {"email": "", "phone": ""}, format="json")
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertIsNone(user.email)
        self.assertIsNone(user.phone)

    def test_a_taken_or_invalid_value_is_refused(self):
        self._user(email="taken@example.com", phone="+8801711000005",
                   name="other")
        user = self._user(name="me")
        client = self._client(user)
        for payload in (
            {"email": "TAKEN@example.com"},
            {"email": "not-an-email"},
            {"phone": "+8801711000005"},
            {"phone": "12345"},
        ):
            resp = client.patch(self.URL, payload, format="json")
            self.assertEqual(resp.status_code, 400, payload)
        user.refresh_from_db()
        self.assertIsNone(user.email)
        self.assertIsNone(user.phone)

    def test_a_rejected_phone_does_not_apply_the_name(self):
        user = self._user(name="atomic")
        resp = self._client(user).patch(self.URL, {
            "first_name": "Changed", "phone": "12"}, format="json")
        self.assertEqual(resp.status_code, 400)
        user.refresh_from_db()
        self.assertNotEqual(user.first_name, "Changed")

    def test_a_value_set_in_the_meantime_is_never_overwritten(self):
        """The fill is conditional: a parallel request that set the email
        first wins, and this request does not replace it."""
        from user_api.serializers import UserSelfUpdateSerializer
        user = self._user(name="race")
        stale = User.objects.get(pk=user.pk)   # still sees an empty email
        User.objects.filter(pk=user.pk).update(email="first@example.com")
        serializer = UserSelfUpdateSerializer(
            stale, data={"email": "second@example.com"}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        user.refresh_from_db()
        self.assertEqual(user.email, "first@example.com")

    def test_role_and_groups_stay_ignored(self):
        user = self._user(name="roles")
        group = Group.objects.create(name="add-group")
        resp = self._client(user).patch(self.URL, {
            "phone": "+8801711000006", "role": "OWNER",
            "groups": [group.id]}, format="json")
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.role, "CUSTOMER")
        self.assertFalse(user.groups.exists())


class LoginCredentialTest(TestCase):
    """Login by email, username or phone, with one error message (#698)."""

    URL = "/api/v1/auth/login/"
    PASSWORD = "TestPass123!"

    def setUp(self):
        self.user = User.objects.create_user(
            username="JohnDoe", email="john@example.com",
            password=self.PASSWORD, phone="+8801711000001")

    def _login(self, credential, password=None):
        return APIClient().post(self.URL, {
            "credential": credential,
            "password": password or self.PASSWORD}, format="json")

    def test_email_and_username_ignore_case(self):
        for credential in ("john@example.com", "JOHN@Example.COM",
                           "JohnDoe", "johndoe", "  JOHNDOE "):
            resp = self._login(credential)
            self.assertEqual(resp.status_code, 200, credential)
            self.assertEqual(resp.json()["user_id"], self.user.id)
            self.assertIn("access", resp.json())

    def test_phone_in_every_accepted_form(self):
        for credential in ("+8801711000001", "8801711000001",
                           "01711000001", "+880 1711-000001",
                           "01711 000001"):
            resp = self._login(credential)
            self.assertEqual(resp.status_code, 200, credential)
            self.assertEqual(resp.json()["user_id"], self.user.id)

    def test_an_unverified_phone_can_log_in(self):
        from sms_api.services.phone_verification import is_phone_verified
        self.assertFalse(is_phone_verified(self.user))
        self.assertEqual(self._login("01711000001").status_code, 200)

    def test_wrong_password_and_unknown_user_look_the_same(self):
        wrong = self._login("john@example.com", "bad-password")
        unknown = self._login("nobody@example.com")
        unknown_phone = self._login("01799999999")
        for resp in (wrong, unknown, unknown_phone):
            self.assertEqual(resp.status_code, 401)
            self.assertNotIn("access", resp.json())
        self.assertEqual(wrong.json(), unknown.json())
        self.assertEqual(wrong.json(), unknown_phone.json())
        self.assertIn("Invalid credential", str(wrong.json()))
        self.assertNotIn("not found", str(unknown.json()).lower())

    def test_a_wrong_password_with_a_phone_is_refused(self):
        self.assertEqual(
            self._login("01711000001", "bad-password").status_code, 401)

    def test_not_phone_like_text_is_not_a_phone(self):
        for credential in ("", "   ", "12345", "+", "abc01711000001"):
            self.assertEqual(self._login(credential).status_code, 400
                             if not credential.strip() else 401, credential)

    def test_a_username_that_looks_like_a_phone_wins(self):
        other = User.objects.create_user(
            username="01711000001", email="digits@example.com",
            password="OtherPass123!")
        resp = self._login("01711000001", "OtherPass123!")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], other.id)
        # ...so the phone owner's password does not work for that text.
        self.assertEqual(self._login("01711000001").status_code, 401)
        # The owner still logs in with the full number.
        self.assertEqual(self._login("+8801711000001").status_code, 200)

    def test_a_deactivated_account_gets_no_tokens(self):
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        resp = self._login("01711000001")
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn("access", resp.json())
        self.assertIn("deactivated", str(resp.json()))
        # A wrong password does not reveal that it is deactivated.
        bad = self._login("john@example.com", "bad-password")
        self.assertEqual(bad.status_code, 401)
        self.assertIn("Invalid credential", str(bad.json()))

    def test_a_soft_deleted_account_is_unknown(self):
        User.objects.filter(pk=self.user.pk).update(is_deleted=True)
        self.assertEqual(self._login("john@example.com").status_code, 401)
        self.assertEqual(self._login("01711000001").status_code, 401)

    def test_an_account_without_a_password_cannot_log_in(self):
        guest = User(username="guest", email="guest@example.com",
                     phone="+8801711000002")
        guest.set_unusable_password()
        guest.save()
        self.assertEqual(
            self._login("guest@example.com", "anything").status_code, 401)
        self.assertEqual(self._login("01711000002").status_code, 401)

    @override_settings(USER_PHONE_LOGIN_PREFIX="+1")
    def test_the_local_prefix_is_a_setting(self):
        User.objects.create_user(
            username="us", email="us@example.com", password=self.PASSWORD,
            phone="+10171100002")
        # "0..." is completed with the configured prefix, not +88.
        self.assertEqual(self._login("0171100002").status_code, 200)
        self.assertEqual(self._login("01711000001").status_code, 401)

    def test_the_django_backend_uses_the_same_lookup(self):
        from django.contrib.auth import authenticate
        self.assertEqual(
            authenticate(username="01711000001", password=self.PASSWORD),
            self.user)
        self.assertEqual(
            authenticate(username="JOHN@example.com", password=self.PASSWORD),
            self.user)
        self.assertIsNone(
            authenticate(username="01711000001", password="bad"))


class UserDuplicatePhoneFilterTest(TestCase):
    """`duplicate_phone` on the users list (issue #700)."""

    URL = "/api/v1/users/"

    def _user(self, name, phone=None, profile_phone=None, role="STAFF"):
        user = User(username=name, email=f"{name}@example.com",
                    phone=phone, role=role)
        user.set_unusable_password()
        user.save()
        if profile_phone is not None or role == "CUSTOMER":
            CustomerProfile.objects.create(
                user=user, phone=profile_phone, customer_type="WEBSITE")
        return user

    def setUp(self):
        # a (staff) and b (customer, number only on the profile) share one.
        self.a = self._user("dup-a", phone="+8801711000100")
        self.b = self._user("dup-b", profile_phone="+8801711000100",
                            role="CUSTOMER")
        # c and d are customers sharing a number only on their profiles.
        self.c = self._user("dup-c", profile_phone="+8801711000200",
                            role="CUSTOMER")
        self.d = self._user("dup-d", profile_phone="+8801711000200",
                            role="CUSTOMER")
        # e has its own User.phone, so its profile phone is not its phone.
        self.e = self._user("dup-e", phone="+8801711000300",
                            profile_phone="+8801711000200", role="CUSTOMER")
        self.unique = self._user("uniq", phone="+8801711000400")
        self.no_phone = self._user("nophone")
        self.blank_profile = self._user("blank", profile_phone="",
                                        role="CUSTOMER")

    def _ids(self, value):
        from user_api.filters import UserFilter
        qs = UserFilter(
            {"duplicate_phone": value}, queryset=User.objects.all()).qs
        return {user.pk for user in qs}

    def test_true_returns_accounts_sharing_their_effective_phone(self):
        self.assertEqual(
            self._ids("true"), {self.a.pk, self.b.pk, self.c.pk, self.d.pk})

    def test_false_returns_everything_else_including_no_phone(self):
        expected = {
            self.e.pk, self.unique.pk, self.no_phone.pk,
            self.blank_profile.pk,
        }
        self.assertTrue(expected <= self._ids("false"))
        self.assertFalse(
            self._ids("false") & {self.a.pk, self.b.pk, self.c.pk,
                                   self.d.pk})

    def test_true_and_false_partition_all_users(self):
        everyone = set(User.objects.values_list("pk", flat=True))
        self.assertEqual(self._ids("true") | self._ids("false"), everyone)
        self.assertFalse(self._ids("true") & self._ids("false"))

    def test_the_filter_omitted_changes_nothing(self):
        from user_api.filters import UserFilter
        qs = UserFilter({}, queryset=User.objects.all()).qs
        self.assertEqual(qs.count(), User.objects.count())

    def test_users_list_endpoint(self):
        owner = User.objects.create_superuser(
            username="dup-owner", email="dup-owner@example.com",
            password="TestPass123!")
        client = APIClient()
        client.force_authenticate(user=owner)
        resp = client.get(f"{self.URL}?duplicate_phone=true&page_size=100")
        self.assertEqual(resp.status_code, 200)
        results = resp.data["results"] if "results" in resp.data \
            else resp.data["data"]["results"]
        usernames = {row["username"] for row in results}
        # The list shows staff and owners only; the duplicates it finds
        # include a collision with a customer's profile phone.
        self.assertIn("dup-a", usernames)
        self.assertNotIn("uniq", usernames)
        self.assertNotIn("dup-b", usernames)


class TokenRefreshDeletedUserTest(TestCase):
    """A deleted user's refresh token is rejected, not a 500 (#183)."""

    URL = "/api/v1/auth/refresh/"

    def test_a_deleted_users_refresh_token_is_rejected_not_a_500(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        user = User.objects.create_user(
            username="to-be-removed", email="to-be-removed@example.com",
            password="TestPass123!")
        refresh = str(RefreshToken.for_user(user))
        user.delete()

        resp = APIClient().post(self.URL, {"refresh": refresh}, format="json")
        self.assertEqual(resp.status_code, 401)
        self.assertNotIn("access", resp.json())

    def test_a_live_users_refresh_token_still_works(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        user = User.objects.create_user(
            username="still-here", email="still-here@example.com",
            password="TestPass123!")
        refresh = str(RefreshToken.for_user(user))

        resp = APIClient().post(self.URL, {"refresh": refresh}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("access", resp.json())
