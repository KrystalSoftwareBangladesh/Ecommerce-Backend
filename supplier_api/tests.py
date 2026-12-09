from django.contrib.auth.models import Permission
from rest_framework.test import APITestCase

from supplier_api.models import PaymentType, Supplier
from user_api.models import User


class SupplierAuthorizationTests(APITestCase):
    """A plain authenticated customer cannot reach supplier records."""

    def setUp(self):
        self.customer = User.objects.create_user(
            username='supplier-customer',
            email='supplier-customer@example.com',
            password='test-pass-123',
            role='CUSTOMER',
        )
        self.staff = User.objects.create_user(
            username='supplier-staff',
            email='supplier-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.supplier = Supplier.objects.create(
            name='Acme Components',
            payment_type=PaymentType.PREPAID,
        )

    def test_customer_cannot_list_or_write_suppliers(self):
        self.client.force_authenticate(user=self.customer)

        self.assertEqual(
            self.client.get('/api/v1/suppliers/').status_code, 403,
        )
        self.assertEqual(
            self.client.post(
                '/api/v1/suppliers/',
                {'name': 'Rogue Supplier', 'payment_type': PaymentType.COD},
                format='json',
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f'/api/v1/suppliers/{self.supplier.id}/',
                {'name': 'Tampered'},
                format='json',
            ).status_code,
            403,
        )

    def test_staff_with_permission_can_list_suppliers(self):
        self.staff.user_permissions.add(
            Permission.objects.get(codename='view_supplier'),
        )
        self.client.force_authenticate(user=self.staff)

        response = self.client.get('/api/v1/suppliers/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 1)
