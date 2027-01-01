import json
import tempfile
import uuid
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APITestCase

from account_api.models import AccountType, ChartOfAccount
from category_api.models import Category
from customer_api.models import CustomerProfile
from product_api.models import Brand, Product, ProductVariant
from inventory_api.models import InventoryMovement, MovementType, ReferenceType
from sale_api.models import PaymentMethod, PaymentStatus, Sale, SaleItem, SaleStatus
from sale_api.services import (
    create_sale,
    get_recent_orders,
    update_sale_status,
)
from transaction_api.models import TransactionStatus, TransactionType
from user_api.models import User


def grant(user, *codenames):
    user.user_permissions.add(*Permission.objects.filter(
        content_type__app_label='sale_api',
        codename__in=codenames,
    ))
    return User.objects.get(pk=user.pk)


class SaleInvoiceGenerationTests(TestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-1',
            email='staff1@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-1',
            email='customer1@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(user=self.customer_user)
        self.product = Product.objects.create(
            name='Demo Product',
            current_selling_price=Decimal('655.00')
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='SKU-001'
        )
        self.cash_account = ChartOfAccount.objects.create(
            name='Cash',
            account_type=AccountType.ASSET,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )

    def _payload(self, invoice_number=None, account=None):
        return {
            'customer': self.customer,
            'account': account or self.cash_account,
            'sale_date': date(2026, 3, 6),
            'invoice_number': invoice_number,
            'discount_amount': Decimal('0.00'),
            'tax_amount': Decimal('32.75'),
            'notes': None,
            'items': [
                {
                    'product_variant': self.variant,
                    'quantity': 1,
                    'unit_price': Decimal('655.00'),
                    'line_total': Decimal('655.00'),
                }
            ]
        }

    def test_create_sale_generates_invoice_number_when_missing(self):
        sale = create_sale(self.staff_user, self._payload(invoice_number=None))

        self.assertIsNotNone(sale.invoice_number)
        self.assertTrue(
            sale.invoice_number.startswith(
                f'{settings.INVOICE_NUMBER_PREFIX}-20260306-'
            )
        )
        self.assertEqual(sale.channel, Sale.SaleChannel.WALK_IN)

    def test_create_sale_generates_invoice_number_when_blank(self):
        sale = create_sale(self.staff_user, self._payload(invoice_number='  '))

        self.assertIsNotNone(sale.invoice_number)
        self.assertTrue(
            sale.invoice_number.startswith(
                f'{settings.INVOICE_NUMBER_PREFIX}-20260306-'
            )
        )

    def test_create_sale_keeps_provided_invoice_number(self):
        sale = create_sale(
            self.staff_user,
            self._payload(invoice_number='MANUAL-INV-1001')
        )

        self.assertEqual(sale.invoice_number, 'MANUAL-INV-1001')

    def test_create_sale_keeps_provided_channel(self):
        payload = self._payload(invoice_number=None)
        payload['channel'] = Sale.SaleChannel.FACEBOOK

        sale = create_sale(self.staff_user, payload)

        self.assertEqual(sale.channel, Sale.SaleChannel.FACEBOOK)
        self.assertEqual(sale.status, SaleStatus.PENDING)

    def test_sale_channel_choices_contract(self):
        self.assertEqual(
            [value for value, _ in Sale.SaleChannel.choices],
            ['Walk-in', 'Facebook', 'Phone', 'Website', 'Instagram', 'WhatsApp']
        )

    def test_sale_status_choices_contract(self):
        self.assertEqual(
            [value for value, _ in SaleStatus.choices],
            [
                'PENDING',
                'CONFIRMED',
                'PROCESSING',
                'PACKAGED',
                'SHIPPED',
                'OUT_OF_DELIVERY',
                'DELIVERED',
                'RETURNED',
                'CANCELLED',
            ]
        )


class SaleStatusTransitionTests(TestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-2',
            email='staff2@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-2',
            email='customer2@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(user=self.customer_user)
        self.product = Product.objects.create(
            name='Transition Product',
            current_selling_price=Decimal('500.00')
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='SKU-STATUS-001'
        )
        self.cash_account = ChartOfAccount.objects.create(
            name='Cash Status',
            account_type=AccountType.ASSET,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        InventoryMovement.objects.create(
            product_variant=self.variant,
            quantity=10,
            movement_type=MovementType.OPENING,
            reference_type=ReferenceType.MANUAL,
            created_by=self.staff_user
        )
        self.sale = create_sale(self.staff_user, {
            'customer': self.customer,
            'account': self.cash_account,
            'sale_date': date(2026, 3, 6),
            'invoice_number': None,
            'discount_amount': Decimal('0.00'),
            'tax_amount': Decimal('0.00'),
            'notes': None,
            'items': [
                {
                    'product_variant': self.variant,
                    'quantity': 2,
                    'unit_price': Decimal('500.00'),
                    'line_total': Decimal('1000.00'),
                }
            ]
        })

    def test_confirm_and_return_adjust_inventory(self):
        sale = update_sale_status(
            self.staff_user,
            self.sale,
            SaleStatus.CONFIRMED
        )
        self.assertEqual(sale.status, SaleStatus.CONFIRMED)
        self.assertIsNotNone(sale.accounting_transaction)
        self.assertEqual(
            sale.accounting_transaction.transaction_type,
            TransactionType.SALE,
        )
        self.assertEqual(
            sale.accounting_transaction.status,
            TransactionStatus.POSTED,
        )

        stock_after_confirm = InventoryMovement.objects.filter(
            product_variant=self.variant
        ).values_list('quantity', flat=True)
        self.assertEqual(sum(stock_after_confirm), 8)

        for next_status in [
            SaleStatus.PROCESSING,
            SaleStatus.PACKAGED,
            SaleStatus.SHIPPED,
            SaleStatus.OUT_OF_DELIVERY,
            SaleStatus.DELIVERED,
            SaleStatus.RETURNED,
        ]:
            sale = update_sale_status(self.staff_user, sale, next_status)

        self.assertEqual(sale.status, SaleStatus.RETURNED)
        self.assertIsNotNone(sale.return_transaction)
        self.assertEqual(
            sale.return_transaction.transaction_type,
            TransactionType.ADJUSTMENT,
        )
        final_stock = InventoryMovement.objects.filter(
            product_variant=self.variant
        ).values_list('quantity', flat=True)
        self.assertEqual(sum(final_stock), 10)

    def test_confirm_requires_account(self):
        sale_without_account = create_sale(self.staff_user, {
            'customer': self.customer,
            'sale_date': date(2026, 3, 6),
            'invoice_number': None,
            'discount_amount': Decimal('0.00'),
            'tax_amount': Decimal('0.00'),
            'notes': None,
            'items': [
                {
                    'product_variant': self.variant,
                    'quantity': 1,
                    'unit_price': Decimal('500.00'),
                    'line_total': Decimal('500.00'),
                }
            ]
        })

        with self.assertRaisesMessage(
            Exception,
            'An account must be selected before confirmation.'
        ):
            update_sale_status(
                self.staff_user,
                sale_without_account,
                SaleStatus.CONFIRMED
            )

    def test_rejects_skipping_statuses(self):
        with self.assertRaisesMessage(
            Exception,
            'Cannot change sale status from PENDING to SHIPPED.'
        ):
            update_sale_status(
                self.staff_user,
                self.sale,
                SaleStatus.SHIPPED
            )


class SaleStatusApiTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-3',
            email='staff3@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-3',
            email='customer3@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user, phone='01711000000')
        self.product = Product.objects.create(
            name='API Product',
            current_selling_price=Decimal('450.00')
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='SKU-API-001'
        )
        self.cash_account = ChartOfAccount.objects.create(
            name='Cash API',
            account_type=AccountType.ASSET,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        self.bank_account = ChartOfAccount.objects.create(
            name='Bank API',
            account_type=AccountType.ASSET,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        self.cash_payment_method = PaymentMethod.objects.create(
            code='CASH',
            name='Cash',
            default_account=self.cash_account,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        InventoryMovement.objects.create(
            product_variant=self.variant,
            quantity=5,
            movement_type=MovementType.OPENING,
            reference_type=ReferenceType.MANUAL,
            created_by=self.staff_user
        )
        self.sale = create_sale(self.staff_user, {
            'customer': self.customer,
            'account': self.cash_account,
            'sale_date': date(2026, 3, 6),
            'invoice_number': None,
            'discount_amount': Decimal('0.00'),
            'tax_amount': Decimal('0.00'),
            'notes': None,
            'items': [
                {
                    'product_variant': self.variant,
                    'quantity': 1,
                    'unit_price': Decimal('450.00'),
                    'line_total': Decimal('450.00'),
                }
            ]
        })
        self.staff_user = grant(self.staff_user, 'view_sale', 'add_sale', 'change_sale', 'delete_sale', 'view_paymentmethod')
        self.client.force_authenticate(user=self.staff_user)

    def test_statuses_endpoint_returns_frontend_contract(self):
        response = self.client.get('/api/v1/sales/statuses/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['default'], SaleStatus.PENDING)
        self.assertEqual(
            response.data['transitions']['PENDING'],
            [SaleStatus.CONFIRMED, SaleStatus.CANCELLED]
        )

    def test_update_status_endpoint_updates_sale(self):
        response = self.client.post(
            f'/api/v1/sales/{self.sale.id}/update-status/',
            {'status': SaleStatus.CONFIRMED},
            format='json'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], SaleStatus.CONFIRMED)
        self.assertEqual(response.data['account']['id'], self.cash_account.id)
        self.assertIsNotNone(response.data['accounting_transaction'])
        self.assertIsNone(response.data['payment_method'])
        self.assertEqual(
            response.data['allowed_next_statuses'],
            [
                {'value': SaleStatus.PROCESSING, 'label': 'Processing'},
            ]
        )

    def test_patch_sale_can_update_status_without_invoice_number(self):
        response = self.client.patch(
            f'/api/v1/sales/{self.sale.id}/',
            {'status': SaleStatus.CONFIRMED},
            format='json'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], SaleStatus.CONFIRMED)

    def test_update_status_endpoint_accepts_account_for_confirm(self):
        sale_without_account = create_sale(self.staff_user, {
            'customer': self.customer,
            'sale_date': date(2026, 3, 6),
            'invoice_number': None,
            'discount_amount': Decimal('0.00'),
            'tax_amount': Decimal('0.00'),
            'notes': None,
            'items': [
                {
                    'product_variant': self.variant,
                    'quantity': 1,
                    'unit_price': Decimal('450.00'),
                    'line_total': Decimal('450.00'),
                }
            ]
        })

        response = self.client.post(
            f'/api/v1/sales/{sale_without_account.id}/update-status/',
            {'status': SaleStatus.CONFIRMED, 'account_id': self.cash_account.id},
            format='json'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], SaleStatus.CONFIRMED)
        self.assertEqual(response.data['account']['id'], self.cash_account.id)
        self.assertIsNotNone(response.data['accounting_transaction'])

    def test_create_sale_resolves_account_from_payment_method(self):
        response = self.client.post(
            '/api/v1/sales/',
            {
                'customer': self.customer.id,
                'payment_method_id': self.cash_payment_method.id,
                'sale_date': '2026-03-06',
                'discount_amount': '0.00',
                'tax_amount': '0.00',
                'notes': None,
                'items': [
                    {
                        'product_variant_id': self.variant.id,
                        'quantity': 1,
                        'unit_price': '450.00',
                    }
                ],
            },
            format='json'
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data['payment_method']['id'],
            self.cash_payment_method.id,
        )
        self.assertEqual(response.data['account']['id'], self.cash_account.id)

    def _phoneless_customer(self):
        user = User.objects.create_user(
            username='customer-nophone',
            email='customer-nophone@example.com',
            role='CUSTOMER',
        )
        return CustomerProfile.objects.create(user=user)

    def test_create_sale_requires_customer_phone(self):
        response = self.client.post('/api/v1/sales/', {
            'customer': self._phoneless_customer().id,
            'payment_method_id': self.cash_payment_method.id,
            'sale_date': '2026-03-06',
            'items': [{
                'product_variant_id': self.variant.id,
                'quantity': 1,
                'unit_price': '450.00',
            }],
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('customer', response.data['errors'])

    def test_update_sale_refuses_switch_to_phoneless_customer(self):
        response = self.client.patch(
            f'/api/v1/sales/{self.sale.id}/',
            {'customer': self._phoneless_customer().id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('customer', response.data['errors'])

    def test_create_sale_rejects_account_override_when_not_allowed(self):
        response = self.client.post(
            '/api/v1/sales/',
            {
                'customer': self.customer.id,
                'payment_method_id': self.cash_payment_method.id,
                'account_id': self.bank_account.id,
                'sale_date': '2026-03-06',
                'discount_amount': '0.00',
                'tax_amount': '0.00',
                'notes': None,
                'items': [
                    {
                        'product_variant_id': self.variant.id,
                        'quantity': 1,
                        'unit_price': '450.00',
                    }
                ],
            },
            format='json'
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            'selected payment method',
            response.data['detail'],
        )

    def test_patch_sale_rejects_invoice_number_updates(self):
        response = self.client.patch(
            f'/api/v1/sales/{self.sale.id}/',
            {'invoice_number': 'NEW-INV-001'},
            format='json'
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data['invoice_number'],
            ['This field is not allowed.']
        )

    def test_payment_method_list_endpoint_returns_default_account_mapping(self):
        response = self.client.get('/api/v1/payment-methods/')

        self.assertEqual(response.status_code, 200)
        result = next(
            item
            for item in response.data['results']
            if item['id'] == self.cash_payment_method.id
        )
        self.assertEqual(result['code'], 'CASH')
        self.assertEqual(result['default_account_id'], self.cash_account.id)
        self.assertEqual(result['default_account']['id'], self.cash_account.id)

    def test_update_status_validation_error_still_returns_400(self):
        response = self.client.post(
            f'/api/v1/sales/{self.sale.id}/update-status/',
            {'status': SaleStatus.SHIPPED},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('Cannot change sale status', response.data['detail'])

    def test_unexpected_errors_are_not_reported_as_400(self):
        from unittest.mock import patch

        self.client.raise_request_exception = False
        cases = [
            (
                'sale_api.views.v1.sale.update_sale_status',
                'post',
                f'/api/v1/sales/{self.sale.id}/update-status/',
                {'status': SaleStatus.CONFIRMED},
            ),
            (
                'sale_api.views.v1.sale.update_sale',
                'patch',
                f'/api/v1/sales/{self.sale.id}/',
                {'notes': 'changed'},
            ),
            (
                'sale_api.views.v1.sale.create_sale',
                'post',
                '/api/v1/sales/',
                {
                    'customer': self.customer.id,
                    'sale_date': '2026-03-06',
                    'items': [{
                        'product_variant_id': self.variant.id,
                        'quantity': 1,
                        'unit_price': '450.00',
                    }],
                },
            ),
        ]
        for target, method, url, payload in cases:
            with self.subTest(target=target), patch(
                target, side_effect=RuntimeError('boom')
            ):
                response = getattr(self.client, method)(
                    url, payload, format='json'
                )
                self.assertEqual(response.status_code, 500)

    def test_customer_cannot_list_or_read_sales(self):
        self.client.force_authenticate(user=self.customer_user)

        self.assertEqual(self.client.get('/api/v1/sales/').status_code, 403)
        self.assertEqual(
            self.client.get(f'/api/v1/sales/{self.sale.id}/').status_code,
            403,
        )

    def test_list_endpoint_returns_payment_status_item_count_and_lean_customer(self):
        # issue #452: the list response was missing payment_status and
        # item_count entirely, and nested a full customer/payment
        # method/account/transaction shape meant for the detail view.
        response = self.client.get('/api/v1/sales/')

        self.assertEqual(response.status_code, 200)
        row = next(
            r for r in response.data['results'] if r['id'] == self.sale.id
        )
        self.assertEqual(row['payment_status'], self.sale.payment_status)
        self.assertEqual(row['item_count'], 1)
        self.assertEqual(row['customer']['full_name'], self.customer.user.full_name)
        self.assertNotIn('phone_verified', row['customer'])
        self.assertNotIn('payment_method', row)
        self.assertNotIn('account', row)
        self.assertNotIn('accounting_transaction', row)

    def test_list_endpoint_query_count_does_not_grow_with_more_sales(self):
        # Guards against the N+1 phone_verified lookup the old nested
        # customer serializer ran once per row (issue #452).
        self.client.get('/api/v1/sales/')  # warm the permission cache

        with CaptureQueriesContext(connection) as small_queries:
            response = self.client.get('/api/v1/sales/')
        self.assertEqual(response.status_code, 200)

        for i in range(10):
            other_customer_user = User.objects.create_user(
                username=f'customer-bulk-{i}',
                email=f'customer-bulk-{i}@example.com',
                password='test-pass-123',
                role='CUSTOMER',
            )
            other_customer = CustomerProfile.objects.create(
                user=other_customer_user, phone=f'017110{i:05d}'
            )
            create_sale(self.staff_user, {
                'customer': other_customer,
                'account': self.cash_account,
                'sale_date': date(2026, 3, 6),
                'invoice_number': None,
                'discount_amount': Decimal('0.00'),
                'tax_amount': Decimal('0.00'),
                'notes': None,
                'items': [
                    {
                        'product_variant': self.variant,
                        'quantity': 1,
                        'unit_price': Decimal('450.00'),
                        'line_total': Decimal('450.00'),
                    }
                ]
            })

        with CaptureQueriesContext(connection) as large_queries:
            response = self.client.get('/api/v1/sales/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(small_queries), len(large_queries))

    def test_customer_cannot_update_or_delete_a_sale(self):
        self.client.force_authenticate(user=self.customer_user)

        self.assertEqual(
            self.client.patch(
                f'/api/v1/sales/{self.sale.id}/',
                {'notes': 'tampered'},
                format='json',
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.delete(f'/api/v1/sales/{self.sale.id}/').status_code,
            403,
        )
        self.sale.refresh_from_db()
        self.assertTrue(self.sale.is_active)


class AccountProvisioningTests(TestCase):
    """Tests for account provisioning functions."""

    def test_shipping_revenue_account_created(self):
        from sale_api.services import (
            get_or_create_shipping_revenue_account,
        )
        account = (
            get_or_create_shipping_revenue_account()
        )
        self.assertEqual(
            account.name, 'Shipping Revenue'
        )
        self.assertEqual(
            account.account_type, AccountType.REVENUE
        )
        self.assertTrue(account.is_active)

    def test_shipping_revenue_reuses_existing(self):
        from sale_api.services import (
            get_or_create_shipping_revenue_account,
        )
        first = (
            get_or_create_shipping_revenue_account()
        )
        second = (
            get_or_create_shipping_revenue_account()
        )
        self.assertEqual(first.id, second.id)

    def test_shipping_revenue_inactive_raises(self):
        from django.core.exceptions import (
            ValidationError,
        )
        from sale_api.services import (
            get_or_create_shipping_revenue_account,
        )
        account = (
            get_or_create_shipping_revenue_account()
        )
        account.is_active = False
        account.save(update_fields=['is_active'])
        with self.assertRaises(ValidationError):
            get_or_create_shipping_revenue_account()

    def test_accounts_receivable_created(self):
        from sale_api.services import (
            get_or_create_accounts_receivable_account,
        )
        account = (
            get_or_create_accounts_receivable_account()
        )
        self.assertEqual(
            account.name, 'Accounts Receivable'
        )
        self.assertEqual(
            account.account_type, AccountType.ASSET
        )
        self.assertTrue(account.is_active)

    def test_accounts_receivable_reuses_existing(
        self,
    ):
        from sale_api.services import (
            get_or_create_accounts_receivable_account,
        )
        first = (
            get_or_create_accounts_receivable_account()
        )
        second = (
            get_or_create_accounts_receivable_account()
        )
        self.assertEqual(first.id, second.id)

    def test_sales_revenue_still_works(self):
        from sale_api.services import (
            get_or_create_sales_revenue_account,
        )
        account = (
            get_or_create_sales_revenue_account()
        )
        self.assertEqual(
            account.name, 'Sales Revenue'
        )
        self.assertEqual(
            account.account_type, AccountType.REVENUE
        )

    def _delete_cod_pm(self):
        """Remove the COD PM created by the data
        migration so tests can set up their own."""
        from django.db import connection
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM sale_api_paymentmethod "
                "WHERE code = 'COD'"
            )

    def test_cod_payment_method_valid(self):
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        self._delete_cod_pm()
        cash = ChartOfAccount.objects.create(
            name='Cash - COD Test',
            account_type=AccountType.ASSET,
        )
        pm = PaymentMethod.objects.create(
            code='COD',
            name='Cash on Delivery',
            default_account=cash,
            allow_account_override=False,
        )
        result = get_or_create_cod_payment_method()
        self.assertEqual(result.id, pm.id)
        self.assertEqual(
            result.default_account.id, cash.id
        )
        self.assertFalse(
            result.allow_account_override
        )

    def test_cod_payment_method_missing(self):
        from django.core.exceptions import (
            ValidationError,
        )
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        self._delete_cod_pm()
        with self.assertRaises(ValidationError):
            get_or_create_cod_payment_method()

    def test_cod_payment_method_no_account(self):
        from django.core.exceptions import (
            ValidationError,
        )
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        self._delete_cod_pm()
        PaymentMethod.objects.create(
            code='COD',
            name='Cash on Delivery',
            default_account=None,
        )
        with self.assertRaises(ValidationError):
            get_or_create_cod_payment_method()

    def test_cod_payment_method_inactive_account(
        self,
    ):
        from django.core.exceptions import (
            ValidationError,
        )
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        self._delete_cod_pm()
        cash = ChartOfAccount.objects.create(
            name='Cash Inactive',
            account_type=AccountType.ASSET,
            is_active=False,
        )
        PaymentMethod.objects.create(
            code='COD',
            name='Cash on Delivery',
            default_account=cash,
        )
        with self.assertRaises(ValidationError):
            get_or_create_cod_payment_method()

    def test_cod_payment_method_wrong_type(self):
        from django.core.exceptions import (
            ValidationError,
        )
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        self._delete_cod_pm()
        rev = ChartOfAccount.objects.create(
            name='Not Cash',
            account_type=AccountType.REVENUE,
        )
        PaymentMethod.objects.create(
            code='COD',
            name='Cash on Delivery',
            default_account=rev,
        )
        with self.assertRaises(ValidationError):
            get_or_create_cod_payment_method()

    def test_pos_payment_method_unchanged(self):
        """Existing POS CASH method must not be
        affected by COD provisioning."""
        pos_cash = ChartOfAccount.objects.create(
            name='Cash',
            account_type=AccountType.ASSET,
        )
        pos_pm = PaymentMethod.objects.create(
            code='CASH',
            name='Cash',
            default_account=pos_cash,
        )
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        # COD PM already exists from data migration
        cod = get_or_create_cod_payment_method()
        pos_pm.refresh_from_db()
        self.assertNotEqual(cod.id, pos_pm.id)
        self.assertEqual(
            pos_pm.default_account.id, pos_cash.id
        )

    def test_cod_different_account_preserved(self):
        """If COD PM references a different active
        ASSET account, the runtime function must
        accept it without overwriting."""
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        self._delete_cod_pm()
        alt_cash = ChartOfAccount.objects.create(
            name='Cash - Alternate',
            account_type=AccountType.ASSET,
        )
        pm = PaymentMethod.objects.create(
            code='COD',
            name='Cash on Delivery',
            default_account=alt_cash,
            allow_account_override=False,
        )
        result = get_or_create_cod_payment_method()
        self.assertEqual(result.id, pm.id)
        self.assertEqual(
            result.default_account.id, alt_cash.id
        )

    def test_cod_deleted_account_raises(self):
        """If COD PM references a soft-deleted
        account, the runtime function must raise."""
        from django.core.exceptions import (
            ValidationError,
        )
        from sale_api.services import (
            get_or_create_cod_payment_method,
        )
        self._delete_cod_pm()
        cash = ChartOfAccount.objects.create(
            name='Cash Deleted',
            account_type=AccountType.ASSET,
        )
        cash.soft_delete()
        PaymentMethod.objects.create(
            code='COD',
            name='Cash on Delivery',
            default_account=cash,
        )
        with self.assertRaises(ValidationError):
            get_or_create_cod_payment_method()

    def test_accounts_receivable_inactive_raises(
        self,
    ):
        from django.core.exceptions import (
            ValidationError,
        )
        from sale_api.services import (
            get_or_create_accounts_receivable_account,
        )
        account = (
            get_or_create_accounts_receivable_account()
        )
        account.is_active = False
        account.save(update_fields=['is_active'])
        with self.assertRaises(ValidationError):
            get_or_create_accounts_receivable_account()


class StorefrontConfirmationTest(TestCase):
    """Tests for storefront (WEBSITE channel)
    order confirmation with reservations."""

    def setUp(self):
        from datetime import timedelta
        from django.utils import timezone
        from inventory_api.models import (
            InventoryReservation,
            ReservationStatus,
        )
        from sale_api.models import Sale
        from customer_api.models import CustomerProfile

        self.user = User.objects.create_user(
            username='web-staff',
            email='web@example.com',
            password='testpass123',
            role='STAFF',
        )
        self.customer = (
            CustomerProfile.objects.create(
                user=self.user,
                customer_type='WEBSITE',
            )
        )
        self.variant = (
            ProductVariant.objects.first()
        )
        if self.variant is None:
            product = Product.objects.create(
                name='Test P',
                slug='test-p-sf',
                current_selling_price=Decimal(
                    '100.00'
                ),
            )
            self.variant = (
                ProductVariant.objects.create(
                    product=product,
                    sku='SF-001',
                )
            )
        self.sale = Sale.objects.create(
            customer=self.customer,
            sale_date=date.today(),
            status=SaleStatus.PENDING,
            channel=Sale.SaleChannel.WEBSITE,
            subtotal_amount=Decimal('200.00'),
            shipping_amount=Decimal('50.00'),
            total_amount=Decimal('250.00'),
            created_by=self.user,
            updated_by=self.user,
        )
        SaleItem.objects.create(
            sale=self.sale,
            product_variant=self.variant,
            quantity=2,
            unit_price=Decimal('100.00'),
            line_total=Decimal('200.00'),
        )
        # Give stock.
        InventoryMovement.objects.create(
            product_variant=self.variant,
            quantity=100,
            movement_type=MovementType.OPENING,
            created_by=self.user,
            updated_by=self.user,
        )
        self.reservation = (
            InventoryReservation.objects.create(
                product_variant=self.variant,
                sale=self.sale,
                quantity=2,
                status=ReservationStatus.ACTIVE,
                expires_at=(
                    timezone.now()
                    + timedelta(minutes=30)
                ),
                created_by=self.user,
                updated_by=self.user,
            )
        )
        self.InventoryReservation = (
            InventoryReservation
        )
        self.ReservationStatus = ReservationStatus

    def test_storefront_confirmation_consumes_reservations(
        self,
    ):
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CONFIRMED,
        )
        self.sale.refresh_from_db()
        self.assertEqual(
            self.sale.status, SaleStatus.CONFIRMED
        )
        self.reservation.refresh_from_db()
        self.assertEqual(
            self.reservation.status,
            self.ReservationStatus.CONSUMED,
        )
        # Movement created.
        movement = (
            InventoryMovement.objects.filter(
                product_variant=self.variant,
                movement_type=MovementType.SALE,
                reference_id=self.sale.pk,
            ).first()
        )
        self.assertIsNotNone(movement)
        self.assertEqual(movement.quantity, -2)

    def test_storefront_confirmation_creates_receivable_accounting(
        self,
    ):
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CONFIRMED,
        )
        self.sale.refresh_from_db()
        self.assertIsNotNone(
            self.sale.accounting_transaction
        )
        self.assertIsNotNone(self.sale.account)
        self.assertEqual(
            self.sale.account.name,
            'Accounts Receivable',
        )

    def test_storefront_confirmation_rejects_expired_reservations(
        self,
    ):
        from datetime import timedelta
        from django.utils import timezone
        self.reservation.expires_at = (
            timezone.now() - timedelta(minutes=1)
        )
        self.reservation.save(
            update_fields=['expires_at']
        )
        with self.assertRaises(Exception):
            update_sale_status(
                self.user,
                self.sale,
                SaleStatus.CONFIRMED,
            )

    def _unreserved_sale(self, quantity=3):
        """A storefront sale placed without a reservation."""
        sale = Sale.objects.create(
            customer=self.customer,
            sale_date=date.today(),
            status=SaleStatus.PENDING,
            channel=Sale.SaleChannel.WEBSITE,
            subtotal_amount=Decimal('100.00') * quantity,
            shipping_amount=Decimal('50.00'),
            total_amount=(
                Decimal('100.00') * quantity + Decimal('50.00')
            ),
            created_by=self.user,
            updated_by=self.user,
        )
        SaleItem.objects.create(
            sale=sale,
            product_variant=self.variant,
            quantity=quantity,
            unit_price=Decimal('100.00'),
            line_total=Decimal('100.00') * quantity,
        )
        return sale

    def test_storefront_confirmation_untracked_item_records_nothing(
        self,
    ):
        # The variant never had stock recorded: the order was
        # placed untracked and confirms without touching stock.
        self.reservation.delete()
        self.sale.delete()
        InventoryMovement.objects.filter(
            product_variant=self.variant,
        ).delete()
        sale = self._unreserved_sale()

        update_sale_status(
            self.user, sale, SaleStatus.CONFIRMED,
        )

        sale.refresh_from_db()
        self.assertEqual(sale.status, SaleStatus.CONFIRMED)
        self.assertIsNotNone(sale.accounting_transaction_id)
        self.assertFalse(
            InventoryMovement.objects.filter(
                product_variant=self.variant,
            ).exists()
        )

    def test_storefront_confirmation_deducts_item_tracked_after_order(
        self,
    ):
        # Opening stock (100 in setUp) was recorded after the
        # order was placed without a reservation: confirmation
        # deducts it like a POS sale.
        sale = self._unreserved_sale(quantity=3)

        update_sale_status(
            self.user, sale, SaleStatus.CONFIRMED,
        )

        movement = InventoryMovement.objects.get(
            product_variant=self.variant,
            movement_type=MovementType.SALE,
            reference_id=sale.id,
        )
        self.assertEqual(movement.quantity, -3)
        self.assertEqual(
            movement.reference_type, ReferenceType.ORDER
        )

    def test_storefront_confirmation_unreserved_item_checks_stock(
        self,
    ):
        from django.core.exceptions import ValidationError
        # Only the setUp reservation (2) is outstanding, so 98
        # units are available; 99 must be refused.
        sale = self._unreserved_sale(quantity=99)

        with self.assertRaises(ValidationError):
            update_sale_status(
                self.user, sale, SaleStatus.CONFIRMED,
            )
        sale.refresh_from_db()
        self.assertEqual(sale.status, SaleStatus.PENDING)

    def test_storefront_return_rejected(self):
        # Must confirm first.
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CONFIRMED,
        )
        with self.assertRaises(Exception):
            update_sale_status(
                self.user,
                self.sale,
                SaleStatus.RETURNED,
            )

    def test_storefront_cancellation_releases_reservations(
        self,
    ):
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CANCELLED,
        )
        self.sale.refresh_from_db()
        self.assertEqual(
            self.sale.status, SaleStatus.CANCELLED
        )
        self.reservation.refresh_from_db()
        self.assertEqual(
            self.reservation.status,
            self.ReservationStatus.RELEASED,
        )

    def test_duplicate_confirmation_idempotent(self):
        """Second confirmation is idempotent."""
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CONFIRMED,
        )
        result = update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CONFIRMED,
        )
        self.assertEqual(
            result.status, SaleStatus.CONFIRMED
        )

    def test_duplicate_cancellation_idempotent(
        self,
    ):
        """Second cancellation must succeed
        (idempotent)."""
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CANCELLED,
        )
        # Status is already CANCELLED.
        result = update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CANCELLED,
        )
        self.assertEqual(
            result.status, SaleStatus.CANCELLED
        )

    def test_confirmed_storefront_cancellation_rejected(
        self,
    ):
        """CONFIRMED→CANCELLED is not allowed for
        storefront orders. The transition check
        rejects it before the WEBSITE branch runs."""
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CONFIRMED,
        )
        with self.assertRaises(Exception):
            update_sale_status(
                self.user,
                self.sale,
                SaleStatus.CANCELLED,
            )
        self.sale.refresh_from_db()
        self.assertEqual(
            self.sale.status, SaleStatus.CONFIRMED
        )

    def test_stale_cancel_after_confirmation_rejected(self):
        """A PENDING copy loaded before confirmation must not
        cancel the confirmed order."""
        from django.core.exceptions import ValidationError

        stale = Sale.objects.get(pk=self.sale.pk)
        update_sale_status(
            self.user, self.sale, SaleStatus.CONFIRMED
        )
        with self.assertRaises(ValidationError):
            update_sale_status(
                self.user, stale, SaleStatus.CANCELLED
            )
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.status, SaleStatus.CONFIRMED)
        self.reservation.refresh_from_db()
        self.assertEqual(
            self.reservation.status,
            self.ReservationStatus.CONSUMED,
        )

    def test_stale_confirmation_after_cancel_rejected(self):
        """A PENDING copy loaded before cancellation must not
        confirm, consume stock or post accounting."""
        from django.core.exceptions import ValidationError

        stale = Sale.objects.get(pk=self.sale.pk)
        update_sale_status(
            self.user, self.sale, SaleStatus.CANCELLED
        )
        with self.assertRaises(ValidationError):
            update_sale_status(
                self.user, stale, SaleStatus.CONFIRMED
            )
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.status, SaleStatus.CANCELLED)
        self.assertIsNone(self.sale.accounting_transaction_id)
        self.assertFalse(
            InventoryMovement.objects.filter(
                movement_type=MovementType.SALE,
                reference_id=self.sale.pk,
            ).exists()
        )
        self.reservation.refresh_from_db()
        self.assertEqual(
            self.reservation.status,
            self.ReservationStatus.RELEASED,
        )


class POSRegressionTest(TestCase):
    """Verify existing POS behavior is unchanged."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='pos-staff',
            email='pos@example.com',
            password='testpass123',
            role='STAFF',
        )
        self.customer = (
            CustomerProfile.objects.create(
                user=self.user,
                customer_type='POS',
            )
        )
        self.variant = (
            ProductVariant.objects.first()
        )
        if self.variant is None:
            product = Product.objects.create(
                name='Test P POS',
                slug='test-p-pos',
                current_selling_price=Decimal(
                    '50.00'
                ),
            )
            self.variant = (
                ProductVariant.objects.create(
                    product=product,
                    sku='POS-001',
                )
            )
        InventoryMovement.objects.create(
            product_variant=self.variant,
            quantity=100,
            movement_type=MovementType.OPENING,
            created_by=self.user,
            updated_by=self.user,
        )
        asset = ChartOfAccount.objects.create(
            name='Cash POS Test',
            account_type=AccountType.ASSET,
        )
        self.pm = PaymentMethod.objects.create(
            code='CASH-POS',
            name='Cash POS',
            default_account=asset,
        )
        self.sale = Sale.objects.create(
            customer=self.customer,
            sale_date=date.today(),
            status=SaleStatus.PENDING,
            channel=Sale.SaleChannel.WALK_IN,
            payment_method=self.pm,
            subtotal_amount=Decimal('100.00'),
            total_amount=Decimal('100.00'),
            created_by=self.user,
            updated_by=self.user,
        )
        SaleItem.objects.create(
            sale=self.sale,
            product_variant=self.variant,
            quantity=2,
            unit_price=Decimal('50.00'),
            line_total=Decimal('100.00'),
        )

    def test_pos_confirmation_uses_deduct_sale_stock(
        self,
    ):
        """POS confirmation uses the original
        _deduct_sale_stock, not reservations."""
        update_sale_status(
            self.user,
            self.sale,
            SaleStatus.CONFIRMED,
        )
        self.sale.refresh_from_db()
        self.assertEqual(
            self.sale.status, SaleStatus.CONFIRMED
        )
        movement = (
            InventoryMovement.objects.filter(
                product_variant=self.variant,
                movement_type=MovementType.SALE,
                reference_id=self.sale.pk,
            ).first()
        )
        self.assertIsNotNone(movement)
        self.assertEqual(movement.quantity, -2)

    def _reserve_for_storefront(self, quantity, expires_in_minutes=30):
        from datetime import timedelta
        from django.utils import timezone
        from inventory_api.models import (
            InventoryReservation,
            ReservationStatus,
        )

        web_sale = Sale.objects.create(
            customer=self.customer,
            sale_date=date.today(),
            channel=Sale.SaleChannel.WEBSITE,
            subtotal_amount=Decimal('0.00'),
            total_amount=Decimal('0.00'),
            created_by=self.user,
            updated_by=self.user,
        )
        return InventoryReservation.objects.create(
            product_variant=self.variant,
            sale=web_sale,
            quantity=quantity,
            status=ReservationStatus.ACTIVE,
            expires_at=(
                timezone.now()
                + timedelta(minutes=expires_in_minutes)
            ),
            created_by=self.user,
            updated_by=self.user,
        )

    def _assert_pos_confirmation_rejected(self):
        from django.core.exceptions import ValidationError

        with self.assertRaisesMessage(
            ValidationError, 'Insufficient stock'
        ):
            update_sale_status(
                self.user, self.sale, SaleStatus.CONFIRMED
            )
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.status, SaleStatus.PENDING)
        self.assertIsNone(self.sale.accounting_transaction_id)
        self.assertFalse(
            InventoryMovement.objects.filter(
                movement_type=MovementType.SALE,
                reference_id=self.sale.pk,
            ).exists()
        )

    def test_pos_confirmation_cannot_take_reserved_stock(self):
        from inventory_api.services.reservation import (
            get_available_stock,
        )

        # Leave one unit unreserved; the POS sale needs two.
        self._reserve_for_storefront(
            get_available_stock(self.variant) - 1
        )
        self._assert_pos_confirmation_rejected()

    def test_expired_reservation_does_not_block_pos(self):
        from inventory_api.services.reservation import (
            get_available_stock,
        )

        self._reserve_for_storefront(
            get_available_stock(self.variant),
            expires_in_minutes=-1,
        )
        sale = update_sale_status(
            self.user, self.sale, SaleStatus.CONFIRMED
        )
        self.assertEqual(sale.status, SaleStatus.CONFIRMED)

    def test_inactive_movements_do_not_count_as_stock(self):
        InventoryMovement.objects.filter(
            product_variant=self.variant,
        ).update(is_active=False)
        self._assert_pos_confirmation_rejected()

    def test_stale_second_confirmation_does_not_repost(self):
        """Confirming again with a PENDING copy loaded before the
        first confirmation must not deduct stock or post twice."""
        stale = Sale.objects.get(pk=self.sale.pk)
        first = update_sale_status(
            self.user, self.sale, SaleStatus.CONFIRMED
        )
        second = update_sale_status(
            self.user, stale, SaleStatus.CONFIRMED
        )
        self.assertEqual(second.status, SaleStatus.CONFIRMED)
        self.assertEqual(
            second.accounting_transaction_id,
            first.accounting_transaction_id,
        )
        self.assertEqual(
            InventoryMovement.objects.filter(
                movement_type=MovementType.SALE,
                reference_id=self.sale.pk,
            ).count(),
            1,
        )

    def test_pos_return_still_works(self):
        """POS return path is unchanged.
        Must follow full lifecycle:
        CONFIRMED→PROCESSING→PACKAGED→SHIPPED
        →OUT_OF_DELIVERY→DELIVERED→RETURNED."""
        statuses = [
            SaleStatus.CONFIRMED,
            SaleStatus.PROCESSING,
            SaleStatus.PACKAGED,
            SaleStatus.SHIPPED,
            SaleStatus.OUT_OF_DELIVERY,
            SaleStatus.DELIVERED,
            SaleStatus.RETURNED,
        ]
        for status in statuses:
            update_sale_status(
                self.user, self.sale, status,
            )
        self.sale.refresh_from_db()
        self.assertEqual(
            self.sale.status, SaleStatus.RETURNED
        )
        self.assertIsNotNone(
            self.sale.return_transaction
        )


class SaleSummaryApiTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-summary',
            email='staff-summary@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-summary',
            email='customer-summary@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user
        )
        self._create_sale(
            SaleStatus.PENDING, Decimal('45000.00'))
        self._create_sale(
            SaleStatus.PENDING, Decimal('1000.00'))
        self._create_sale(
            SaleStatus.DELIVERED, Decimal('2500.50'))
        self.staff_user = grant(self.staff_user, 'view_sale', 'add_sale', 'change_sale', 'delete_sale')
        self.client.force_authenticate(user=self.staff_user)

    def _create_sale(self, sale_status, total_amount):
        sale = Sale.objects.create(
            customer=self.customer,
            sale_date=date(2026, 11, 1),
            status=sale_status,
            subtotal_amount=total_amount,
            total_amount=total_amount,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        return sale

    def test_summary_returns_counts_by_status(self):
        response = self.client.get('/api/v1/sales/summary/')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        expected = {value: 0 for value, _ in SaleStatus.choices}
        expected.update({
            SaleStatus.PENDING: 2,
            SaleStatus.DELIVERED: 1,
        })
        self.assertEqual(response.data['data'], expected)

    def test_amount_summary_returns_decimal_strings(self):
        response = self.client.get(
            '/api/v1/sales/amount-summary/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        expected = {
            value: '0.00' for value, _ in SaleStatus.choices
        }
        expected.update({
            SaleStatus.PENDING: '46000.00',
            SaleStatus.DELIVERED: '2500.50',
        })
        self.assertEqual(response.data['data'], expected)

    def test_pending_count_counts_active_pending_sales(self):
        response = self.client.get(
            '/api/v1/sales/pending-count/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        self.assertEqual(
            response.data['data'],
            {'pending_orders': 2},
        )

    def test_pending_count_excludes_inactive_sales(self):
        sale = self._create_sale(
            SaleStatus.PENDING, Decimal('500.00'))
        sale.is_active = False
        sale.save(update_fields=['is_active'])

        response = self.client.get(
            '/api/v1/sales/pending-count/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['data'],
            {'pending_orders': 2},
        )

    def test_summary_ignores_ordering_param(self):
        response = self.client.get(
            '/api/v1/sales/summary/?ordering=total_amount'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['data'][SaleStatus.PENDING], 2
        )

    def test_summary_respects_list_filters(self):
        response = self.client.get(
            '/api/v1/sales/summary/?status=' + SaleStatus.PENDING
        )

        self.assertEqual(response.status_code, 200)
        expected = {value: 0 for value, _ in SaleStatus.choices}
        expected[SaleStatus.PENDING] = 2
        self.assertEqual(response.data['data'], expected)

    def test_summary_zero_defaults_when_no_sales_match(self):
        expected_counts = {
            value: 0 for value, _ in SaleStatus.choices
        }
        expected_amounts = {
            value: '0.00' for value, _ in SaleStatus.choices
        }

        summary = self.client.get(
            '/api/v1/sales/summary/?channel=Instagram'
        )
        amount_summary = self.client.get(
            '/api/v1/sales/amount-summary/?channel=Instagram'
        )

        self.assertEqual(summary.status_code, 200)
        self.assertEqual(summary.data['data'], expected_counts)
        self.assertEqual(amount_summary.status_code, 200)
        self.assertEqual(
            amount_summary.data['data'], expected_amounts
        )


class SalePerformanceReportApiTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-perf',
            email='staff-perf@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-perf',
            email='customer-perf@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user
        )
        self.today = timezone.now().date()
        self.staff_user = grant(self.staff_user, 'view_sale', 'add_sale', 'change_sale', 'delete_sale')
        self.client.force_authenticate(user=self.staff_user)

    def _create_sale(
        self, sale_date, total_amount=Decimal('100.00'),
        channel=Sale.SaleChannel.WALK_IN, sale_status=SaleStatus.PENDING,
        is_active=True,
    ):
        sale = Sale.objects.create(
            customer=self.customer,
            sale_date=sale_date,
            status=sale_status,
            channel=channel,
            subtotal_amount=total_amount,
            total_amount=total_amount,
            is_active=is_active,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        return sale

    def test_default_days_returns_90_day_window_with_zero_fill(self):
        self._create_sale(self.today, Decimal('100.00'))
        start_date = self.today - timedelta(days=89)
        self._create_sale(start_date, Decimal('50.00'))

        response = self.client.get('/api/v1/sales/reports/performance/')

        self.assertEqual(response.status_code, 200)
        data = response.data['data']
        self.assertEqual(data['period']['days'], 90)
        self.assertEqual(str(data['period']['start_date']), str(start_date))
        self.assertEqual(str(data['period']['end_date']), str(self.today))
        self.assertEqual(len(data['daily_trend']), 90)
        self.assertEqual(data['overview']['total_orders'], 2)
        self.assertEqual(data['overview']['total_revenue'], '150.00')
        self.assertEqual(
            data['overview']['average_order_value'], '75.00'
        )
        zero_days = [
            row for row in data['daily_trend']
            if row['order_count'] == 0
        ]
        self.assertEqual(len(zero_days), 88)
        for row in zero_days:
            self.assertEqual(row['revenue'], '0.00')

    def test_sale_just_outside_window_lands_in_previous_period(self):
        start_date = self.today - timedelta(days=9)
        previous_sale_date = start_date - timedelta(days=1)
        self._create_sale(previous_sale_date, Decimal('200.00'))
        self._create_sale(start_date, Decimal('100.00'))

        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=10'
        )

        self.assertEqual(response.status_code, 200)
        data = response.data['data']
        self.assertEqual(data['overview']['total_orders'], 1)
        self.assertEqual(data['overview']['total_revenue'], '100.00')
        self.assertEqual(data['comparison']['previous_period_orders'], 1)
        self.assertEqual(
            data['comparison']['previous_period_revenue'], '200.00'
        )
        self.assertEqual(
            data['comparison']['order_growth_percentage'], 0.0
        )
        self.assertEqual(
            data['comparison']['revenue_growth_percentage'], -50.0
        )

    def test_sale_before_previous_window_is_excluded(self):
        start_date = self.today - timedelta(days=9)
        previous_start_date = start_date - timedelta(days=10)
        too_old = previous_start_date - timedelta(days=1)
        self._create_sale(too_old, Decimal('999.00'))

        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=10'
        )

        data = response.data['data']
        self.assertEqual(data['comparison']['previous_period_orders'], 0)
        self.assertEqual(
            data['comparison']['previous_period_revenue'], '0.00'
        )
        self.assertIsNone(
            data['comparison']['order_growth_percentage']
        )
        self.assertIsNone(
            data['comparison']['revenue_growth_percentage']
        )

    def test_growth_percentage_null_when_previous_period_empty(self):
        self._create_sale(self.today, Decimal('100.00'))

        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=10'
        )

        data = response.data['data']
        self.assertIsNone(
            data['comparison']['order_growth_percentage']
        )
        self.assertIsNone(
            data['comparison']['revenue_growth_percentage']
        )

    def test_soft_deleted_sales_are_excluded(self):
        self._create_sale(self.today, Decimal('500.00'), is_active=False)

        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=10'
        )

        data = response.data['data']
        self.assertEqual(data['overview']['total_orders'], 0)
        self.assertEqual(data['overview']['total_revenue'], '0.00')
        self.assertEqual(data['overview']['average_order_value'], '0.00')

    def test_today_count_and_last_order_details(self):
        self.customer_user.first_name = 'Perf'
        self.customer_user.last_name = 'Customer'
        self.customer_user.save()
        self._create_sale(
            self.today - timedelta(days=30), Decimal('50.00')
        )
        last_sale = self._create_sale(self.today, Decimal('150.00'))

        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=10'
        )

        data = response.data['data']
        self.assertEqual(data['today_orders'], 1)
        last_order = data['last_order']
        self.assertEqual(last_order['id'], last_sale.id)
        self.assertEqual(
            last_order['customer_name'], 'Perf Customer'
        )
        self.assertEqual(
            last_order['customer_email'], 'customer-perf@example.com'
        )
        self.assertEqual(str(last_order['sale_date']), str(self.today))
        self.assertIsNotNone(last_order['created_at'])
        self.assertEqual(last_order['total_amount'], '150.00')

    def test_no_sales_returns_zero_today_count_and_null_last_order(self):
        response = self.client.get('/api/v1/sales/reports/performance/')

        data = response.data['data']
        self.assertEqual(data['today_orders'], 0)
        self.assertIsNone(data['last_order'])

    def test_today_count_and_last_order_respect_filters(self):
        self._create_sale(
            self.today, Decimal('100.00'), channel=Sale.SaleChannel.WEBSITE
        )
        phone_sale = self._create_sale(
            self.today, Decimal('300.00'), channel=Sale.SaleChannel.PHONE
        )

        response = self.client.get(
            '/api/v1/sales/reports/performance/'
            '?days=10&channel=Phone'
        )

        data = response.data['data']
        self.assertEqual(data['today_orders'], 1)
        self.assertEqual(data['last_order']['id'], phone_sale.id)

    def test_channel_filter_applies_to_both_periods(self):
        start_date = self.today - timedelta(days=9)
        previous_sale_date = start_date - timedelta(days=1)
        self._create_sale(
            self.today, Decimal('100.00'), channel=Sale.SaleChannel.WEBSITE
        )
        self._create_sale(
            previous_sale_date, Decimal('200.00'),
            channel=Sale.SaleChannel.WEBSITE,
        )
        self._create_sale(
            self.today, Decimal('300.00'), channel=Sale.SaleChannel.PHONE
        )

        response = self.client.get(
            '/api/v1/sales/reports/performance/'
            '?days=10&channel=Website'
        )

        data = response.data['data']
        self.assertEqual(data['overview']['total_orders'], 1)
        self.assertEqual(data['overview']['total_revenue'], '100.00')
        self.assertEqual(data['comparison']['previous_period_orders'], 1)
        self.assertEqual(
            data['comparison']['previous_period_revenue'], '200.00'
        )

    def test_days_rejects_zero(self):
        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=0'
        )

        self.assertEqual(response.status_code, 400)

    def test_days_rejects_over_365(self):
        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=366'
        )

        self.assertEqual(response.status_code, 400)

    def test_days_rejects_non_integer(self):
        response = self.client.get(
            '/api/v1/sales/reports/performance/?days=abc'
        )

        self.assertEqual(response.status_code, 400)

    def test_overview_delivered_order_amount_counts_delivered_only(self):
        self._create_sale(
            self.today, Decimal('300.00'),
            sale_status=SaleStatus.DELIVERED,
        )
        self._create_sale(
            self.today, Decimal('150.00'),
            sale_status=SaleStatus.PENDING,
        )
        self._create_sale(
            self.today, Decimal('200.00'),
            sale_status=SaleStatus.RETURNED,
        )

        response = self.client.get('/api/v1/sales/reports/performance/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            str(
                response.data['data']['overview'][
                    'delivered_order_amount'
                ]
            ),
            '300.00',
        )

    def test_overview_delivered_order_amount_zero_without_delivered(self):
        self._create_sale(
            self.today, Decimal('100.00'),
            sale_status=SaleStatus.PENDING,
        )

        response = self.client.get('/api/v1/sales/reports/performance/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            str(
                response.data['data']['overview'][
                    'delivered_order_amount'
                ]
            ),
            '0.00',
        )

    def test_delivered_order_amount_no_query_growth_with_sales(self):
        for _ in range(2):
            self._create_sale(
                self.today, Decimal('100.00'),
                sale_status=SaleStatus.DELIVERED,
            )

        # Warm the staff user's permission cache: model-permission checks
        # query it once per user instance, which the test client reuses
        # across requests, so an unwarmed first call isn't comparable.
        self.client.get('/api/v1/sales/reports/performance/')

        with CaptureQueriesContext(connection) as small_queries:
            response = self.client.get(
                '/api/v1/sales/reports/performance/'
            )
        self.assertEqual(response.status_code, 200)

        for _ in range(10):
            self._create_sale(
                self.today, Decimal('100.00'),
                sale_status=SaleStatus.DELIVERED,
            )

        with CaptureQueriesContext(connection) as large_queries:
            response = self.client.get(
                '/api/v1/sales/reports/performance/'
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(small_queries), len(large_queries))


class SaleTrackingApiTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff1', email='staff1@example.com', password='pw',
            is_staff=True, is_superuser=True,
        )
        self.customer_user = User.objects.create_user(
            username='cust1', email='cust1@example.com', password='pw',
        )
        self.customer = CustomerProfile.objects.create(user=self.customer_user)
        self.product = Product.objects.create(
            name='Laptop', current_selling_price=Decimal('50.00'),
            created_by=self.staff_user, updated_by=self.staff_user,
        )
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='LAP-15'
        )

    def _create_tracked_sale(self, invoice_number, is_active=True):
        sale = Sale.objects.create(
            customer=self.customer,
            invoice_number=invoice_number,
            sale_date=date(2026, 11, 27),
            status=SaleStatus.SHIPPED,
            subtotal_amount=Decimal('100.00'),
            total_amount=Decimal('110.00'),
            is_active=is_active,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        SaleItem.objects.create(
            sale=sale,
            product_variant=self.variant,
            quantity=2,
            unit_price=Decimal('50.00'),
            line_total=Decimal('100.00'),
        )
        return sale

    def test_track_is_public_and_returns_order_details(self):
        self._create_tracked_sale('SALE-20261127-000001')

        response = self.client.get(
            '/api/v1/sales/track/SALE-20261127-000001/'
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['invoice_number'], 'SALE-20261127-000001'
        )
        self.assertEqual(response.data['status'], SaleStatus.SHIPPED)
        self.assertEqual(response.data['status_label'], 'Shipped')
        self.assertEqual(len(response.data['items']), 1)
        item = response.data['items'][0]
        self.assertEqual(item['product_name'], 'Laptop')
        self.assertEqual(item['sku'], 'LAP-15')
        self.assertEqual(item['quantity'], 2)
        self.assertEqual(Decimal(item['line_total']), Decimal('100.00'))

    def test_track_hides_customer_and_payment_data(self):
        self._create_tracked_sale('SALE-20261127-000002')

        response = self.client.get(
            '/api/v1/sales/track/SALE-20261127-000002/'
        )

        self.assertEqual(response.status_code, 200)
        allowed = {
            'invoice_number', 'sale_date', 'created_at',
            'status', 'status_label',
            'subtotal_amount', 'discount_amount', 'tax_amount',
            'shipping_amount', 'total_amount',
            'shipping_method_snapshot', 'items',
        }
        self.assertEqual(set(response.data.keys()), allowed)

    def test_track_finds_invoice_number_with_periods(self):
        self._create_tracked_sale('INV.2026.001')

        response = self.client.get('/api/v1/sales/track/INV.2026.001/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['invoice_number'], 'INV.2026.001')

    def test_track_returns_404_for_unknown_invoice(self):
        response = self.client.get(
            '/api/v1/sales/track/SALE-DOES-NOT-EXIST/'
        )

        self.assertEqual(response.status_code, 404)

    def test_track_returns_404_for_soft_deleted_sale(self):
        self._create_tracked_sale('SALE-20261127-000003', is_active=False)

        response = self.client.get(
            '/api/v1/sales/track/SALE-20261127-000003/'
        )

        self.assertEqual(response.status_code, 404)


class SaleDetailProductSlugTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-slug',
            email='staffslug@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-slug',
            email='customerslug@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user
        )
        self.cash_account = ChartOfAccount.objects.create(
            name='Cash Slug',
            account_type=AccountType.ASSET,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        self.staff_user = grant(self.staff_user, 'view_sale', 'add_sale', 'change_sale', 'delete_sale')
        self.client.force_authenticate(user=self.staff_user)

    def _create_sale_with_items(self, count, sku_prefix, name_prefix):
        items = []
        for index in range(count):
            product = Product.objects.create(
                name=f'{name_prefix} Product {index}',
                current_selling_price=Decimal('100.00')
            )
            variant = ProductVariant.objects.create(
                product=product,
                sku=f'{sku_prefix}-{index}'
            )
            InventoryMovement.objects.create(
                product_variant=variant,
                quantity=5,
                movement_type=MovementType.OPENING,
                reference_type=ReferenceType.MANUAL,
                created_by=self.staff_user
            )
            items.append({
                'product_variant': variant,
                'quantity': 1,
                'unit_price': Decimal('100.00'),
                'line_total': Decimal('100.00'),
            })
        return create_sale(self.staff_user, {
            'customer': self.customer,
            'account': self.cash_account,
            'sale_date': date(2026, 11, 25),
            'invoice_number': None,
            'discount_amount': Decimal('0.00'),
            'tax_amount': Decimal('0.00'),
            'notes': None,
            'items': items,
        })

    def test_detail_items_include_product_slug(self):
        sale = self._create_sale_with_items(2, 'SKU-SLUG', 'Slug')

        response = self.client.get(f'/api/v1/sales/{sale.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['items']), 2)
        expected = {
            item.product_variant_id: item.product_variant.product.slug
            for item in sale.items.all()
        }
        for item in response.data['items']:
            variant_id = item['product_variant']['id']
            self.assertEqual(item['product_slug'], expected[variant_id])

    def test_detail_product_slug_no_query_growth_per_item(self):
        small_sale = self._create_sale_with_items(1, 'SKU-SMALL', 'Small')
        large_sale = self._create_sale_with_items(3, 'SKU-LARGE', 'Large')

        # Warm the staff user's permission cache: model-permission checks
        # query it once per user instance, which the test client reuses
        # across requests, so an unwarmed first call isn't comparable.
        self.client.get(f'/api/v1/sales/{small_sale.id}/')

        with CaptureQueriesContext(connection) as small_queries:
            response = self.client.get(f'/api/v1/sales/{small_sale.id}/')
        self.assertEqual(response.status_code, 200)

        with CaptureQueriesContext(connection) as large_queries:
            response = self.client.get(f'/api/v1/sales/{large_sale.id}/')
        self.assertEqual(response.status_code, 200)

        for item in response.data['items']:
            self.assertTrue(item['product_slug'])
        self.assertEqual(len(small_queries), len(large_queries))

    def test_detail_hides_internal_fields(self):
        sale = self._create_sale_with_items(1, 'SKU-TRIM', 'Trim')

        response = self.client.get(f'/api/v1/sales/{sale.id}/')

        self.assertEqual(response.status_code, 200)
        for field in ('idempotency_key', 'request_fingerprint',
                      'deleted_at', 'created_by', 'updated_by'):
            self.assertNotIn(field, response.data)
        for field in ('shipping_address_snapshot',
                      'billing_address_snapshot',
                      'shipping_method_snapshot', 'payment_status',
                      'channel', 'customer', 'items'):
            self.assertIn(field, response.data)

    def test_detail_item_variant_is_compact(self):
        sale = self._create_sale_with_items(1, 'SKU-COMPACT', 'Compact')

        response = self.client.get(f'/api/v1/sales/{sale.id}/')

        variant = response.data['items'][0]['product_variant']
        self.assertEqual(
            set(variant),
            {'id', 'sku', 'name', 'color', 'size', 'product'},
        )
class SaleSalesByCategoryApiTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-by-category',
            email='staff-by-category@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-by-category',
            email='customer-by-category@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user
        )
        self.today = timezone.now().date()
        self.staff_user = grant(self.staff_user, 'view_sale', 'add_sale', 'change_sale', 'delete_sale')
        self.client.force_authenticate(user=self.staff_user)

    def _create_category(self, name, parent=None):
        return Category.objects.create(
            name=name,
            parent=parent,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )

    def _create_variant(self, sku, name, *categories):
        product = Product.objects.create(
            name=name,
            slug=sku.lower(),
            current_selling_price=Decimal('100.00'),
        )
        if categories:
            product.categories.set(categories)
        return ProductVariant.objects.create(
            product=product,
            sku=sku,
        )

    def _create_sale(
        self, variant, line_total,
        sale_status=SaleStatus.DELIVERED, sale_date=None,
        is_active=True, quantity=1,
    ):
        sale = Sale.objects.create(
            customer=self.customer,
            sale_date=sale_date or self.today,
            status=sale_status,
            subtotal_amount=line_total,
            total_amount=line_total,
            created_by=self.staff_user,
            updated_by=self.staff_user,
            is_active=is_active,
        )
        SaleItem.objects.create(
            sale=sale,
            product_variant=variant,
            quantity=quantity,
            unit_price=line_total,
            line_total=line_total,
        )
        return sale

    def test_groups_by_top_level_category_with_units(self):
        electronics = self._create_category('Electronics')
        phones = self._create_category('Phones', parent=electronics)
        apparel = self._create_category('Apparel')
        self._create_sale(
            self._create_variant('SKU-EL-1', 'Phone X', phones),
            Decimal('300.00'),
            quantity=2,
        )
        self._create_sale(
            self._create_variant('SKU-AP-1', 'Shirt', apparel),
            Decimal('100.00'),
        )

        response = self.client.get(
            '/api/v1/sales/reports/by-category/'
        )

        self.assertEqual(response.status_code, 200)
        data = response.data['data']
        self.assertEqual(data['total_sales'], '400.00')
        self.assertEqual(data['period']['days'], 90)
        self.assertEqual(
            data['period']['start_date'],
            str(self.today - timedelta(days=89)),
        )
        self.assertEqual(
            data['period']['end_date'], str(self.today)
        )
        self.assertEqual(
            [
                (
                    row['id'], row['name'], row['slug'],
                    row['sales_amount'], row['units_sold'],
                )
                for row in data['categories']
            ],
            [
                (electronics.id, 'Electronics', 'electronics',
                 '300.00', 2),
                (apparel.id, 'Apparel', 'apparel',
                 '100.00', 1),
            ],
        )

    def test_excludes_cancelled_returned_and_inactive(self):
        category = self._create_category('Apparel')
        variant = self._create_variant('SKU-EX-1', 'Shoes', category)
        for sale_status in (
            SaleStatus.CANCELLED,
            SaleStatus.RETURNED,
        ):
            self._create_sale(
                variant, Decimal('500.00'),
                sale_status=sale_status,
            )
        self._create_sale(
            variant, Decimal('200.00'), is_active=False,
        )

        response = self.client.get(
            '/api/v1/sales/reports/by-category/'
        )

        self.assertEqual(response.status_code, 200)
        data = response.data['data']
        self.assertEqual(data['total_sales'], '0.00')
        self.assertEqual(data['categories'], [])

    def test_uncategorized_products_bucket(self):
        variant = self._create_variant('SKU-NC-1', 'Loose Item')

        self._create_sale(variant, Decimal('120.00'))

        response = self.client.get(
            '/api/v1/sales/reports/by-category/'
        )

        data = response.data['data']
        self.assertEqual(data['total_sales'], '120.00')
        self.assertEqual(
            [
                (row['id'], row['name'], row['slug'],
                 row['sales_amount'], row['units_sold'])
                for row in data['categories']
            ],
            [
                (None, 'Uncategorized', None,
                 '120.00', 1),
            ],
        )

    def test_multi_category_product_counted_in_each(self):
        audio = self._create_category('Audio')
        gadgets = self._create_category('Gadgets')
        variant = self._create_variant(
            'SKU-MC-1', 'Speaker', audio, gadgets
        )

        self._create_sale(variant, Decimal('100.00'))

        response = self.client.get(
            '/api/v1/sales/reports/by-category/'
        )

        data = response.data['data']
        self.assertEqual(data['total_sales'], '200.00')
        self.assertEqual(
            [
                (row['name'], row['sales_amount'], row['units_sold'])
                for row in data['categories']
            ],
            [
                ('Audio', '100.00', 1),
                ('Gadgets', '100.00', 1),
            ],
        )

    def test_respects_days_window(self):
        category = self._create_category('Apparel')
        variant = self._create_variant('SKU-DW-1', 'Pants', category)
        self._create_sale(
            variant, Decimal('50.00'),
            sale_date=self.today - timedelta(days=10),
        )
        self._create_sale(variant, Decimal('150.00'))

        response = self.client.get(
            '/api/v1/sales/reports/by-category/?days=5'
        )
        self.assertEqual(
            response.data['data']['total_sales'], '150.00'
        )

        response = self.client.get(
            '/api/v1/sales/reports/by-category/?days=30'
        )
        self.assertEqual(
            response.data['data']['total_sales'], '200.00'
        )

    def test_days_validation(self):
        self.assertEqual(
            self.client.get(
                '/api/v1/sales/reports/by-category/?days=0'
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.get(
                '/api/v1/sales/reports/by-category/?days=366'
            ).status_code,
            400,
        )


class SaleSalesByBrandApiTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-by-brand',
            email='staff-by-brand@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-by-brand',
            email='customer-by-brand@example.com',
            password='test-pass-123',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user
        )
        self.today = timezone.now().date()
        self.staff_user = grant(self.staff_user, 'view_sale', 'add_sale', 'change_sale', 'delete_sale')
        self.client.force_authenticate(user=self.staff_user)

    def _create_brand(self, name):
        return Brand.objects.create(
            name=name,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )

    def _create_variant(self, sku, name, brand=None):
        product = Product.objects.create(
            name=name,
            slug=sku.lower(),
            current_selling_price=Decimal('100.00'),
            brand=brand,
        )
        return ProductVariant.objects.create(
            product=product,
            sku=sku,
        )

    def _create_sale(
        self, variant, line_total,
        sale_status=SaleStatus.DELIVERED, sale_date=None,
        is_active=True, quantity=1,
    ):
        sale = Sale.objects.create(
            invoice_number=f"INV-{uuid.uuid4()}",
            customer=self.customer,
            sale_date=sale_date or self.today,
            status=sale_status,
            is_active=is_active,
            total_amount=line_total,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        SaleItem.objects.create(
            sale=sale,
            product_variant=variant,
            quantity=quantity,
            unit_price=Decimal('100.00'),
            line_total=line_total,
        )
        return sale

    def test_groups_by_brand_with_units(self):
        brand_a = self._create_brand('Brand A')
        brand_b = self._create_brand('Brand B')
        variant_a = self._create_variant('SKU-A', 'Laptop', brand_a)
        variant_b = self._create_variant('SKU-B', 'Mouse', brand_b)

        self._create_sale(variant_a, Decimal('200.00'), quantity=2)
        self._create_sale(variant_b, Decimal('100.00'))

        response = self.client.get(
            '/api/v1/sales/reports/by-brand/?days=30'
        )
        self.assertEqual(response.status_code, 200)
        data = response.data['data']
        self.assertEqual(data['total_sales'], '300.00')
        self.assertEqual(data['period']['days'], 30)
        rows = data['brands']
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            (rows[0]['name'], rows[0]['slug']),
            ('Brand A', 'brand-a'),
        )
        self.assertEqual(rows[0]['id'], brand_a.id)
        self.assertEqual(rows[0]['sales_amount'], '200.00')
        self.assertEqual(rows[0]['units_sold'], 2)
        self.assertEqual(
            (rows[1]['name'], rows[1]['slug']),
            ('Brand B', 'brand-b'),
        )
        self.assertEqual(rows[1]['id'], brand_b.id)
        self.assertEqual(rows[1]['sales_amount'], '100.00')
        self.assertEqual(rows[1]['units_sold'], 1)

    def test_excludes_cancelled_returned_and_inactive(self):
        brand_a = self._create_brand('Brand A')
        brand_b = self._create_brand('Brand B')
        variant_a = self._create_variant('SKU-A', 'Laptop', brand_a)
        variant_b = self._create_variant('SKU-B', 'Mouse', brand_b)

        self._create_sale(variant_a, Decimal('200.00'))
        self._create_sale(
            variant_b, Decimal('50.00'),
            sale_status=SaleStatus.CANCELLED,
        )
        self._create_sale(
            variant_b, Decimal('60.00'),
            sale_status=SaleStatus.RETURNED,
        )
        self._create_sale(
            variant_b, Decimal('70.00'), is_active=False,
        )
        self._create_sale(
            variant_b, Decimal('100.00'),
            sale_status=SaleStatus.CONFIRMED,
        )

        response = self.client.get(
            '/api/v1/sales/reports/by-brand/?days=30'
        )
        data = response.data['data']
        self.assertEqual(data['total_sales'], '300.00')
        rows = data['brands']
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            (rows[0]['name'], rows[0]['sales_amount']),
            ('Brand A', '200.00'),
        )
        self.assertEqual(
            (rows[1]['name'], rows[1]['sales_amount']),
            ('Brand B', '100.00'),
        )

    def test_unbranded_products_reported_as_unbranded(self):
        variant = self._create_variant('SKU-C', 'Cable')
        self._create_sale(variant, Decimal('40.00'))

        response = self.client.get(
            '/api/v1/sales/reports/by-brand/?days=30'
        )
        rows = response.data['data']['brands']
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]['id'])
        self.assertEqual(rows[0]['name'], 'Unbranded')
        self.assertIsNone(rows[0]['slug'])
        self.assertEqual(rows[0]['sales_amount'], '40.00')
        self.assertEqual(rows[0]['units_sold'], 1)

    def test_respects_days_window(self):
        brand_a = self._create_brand('Brand A')
        variant_a = self._create_variant('SKU-A', 'Laptop', brand_a)
        self._create_sale(
            variant_a, Decimal('150.00'),
            sale_date=self.today - timedelta(days=100),
        )
        self._create_sale(
            variant_a, Decimal('50.00'),
            sale_date=self.today - timedelta(days=10),
        )
        self._create_sale(
            variant_a, Decimal('25.00'),
            sale_date=self.today - timedelta(days=3),
        )

        response = self.client.get(
            '/api/v1/sales/reports/by-brand/?days=5'
        )
        self.assertEqual(
            response.data['data']['total_sales'], '25.00'
        )

        response = self.client.get(
            '/api/v1/sales/reports/by-brand/?days=30'
        )
        self.assertEqual(
            response.data['data']['total_sales'], '75.00'
        )

    def test_days_validation(self):
        self.assertEqual(
            self.client.get(
                '/api/v1/sales/reports/by-brand/?days=0'
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.get(
                '/api/v1/sales/reports/by-brand/?days=366'
            ).status_code,
            400,
        )


class RecentOrdersApiTests(APITestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='staff-recent',
            email='staff-recent@example.com',
            password='test-pass-123',
            role='STAFF'
        )
        self.customer_user = User.objects.create_user(
            username='customer-recent',
            email='customer-recent@example.com',
            password='test-pass-123',
            first_name='Jane',
            last_name='Doe',
            role='CUSTOMER'
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user
        )
        self.product = Product.objects.create(
            name='Demo Product',
            current_selling_price=Decimal('655.00'),
        )
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='SKU-RECENT-001',
        )
        self.staff_user = grant(self.staff_user, 'view_sale', 'add_sale', 'change_sale', 'delete_sale')
        self.client.force_authenticate(user=self.staff_user)

    def _create_sale(self, sale_date, sale_status=SaleStatus.PENDING,
                      total_amount=Decimal('100.00'), is_active=True):
        sale = Sale.objects.create(
            customer=self.customer,
            sale_date=sale_date,
            invoice_number=f'INV-{sale_date.isoformat()}-{total_amount}',
            status=sale_status,
            subtotal_amount=total_amount,
            total_amount=total_amount,
            is_active=is_active,
            created_by=self.staff_user,
            updated_by=self.staff_user,
        )
        SaleItem.objects.create(
            sale=sale,
            product_variant=self.variant,
            quantity=1,
            unit_price=total_amount,
            line_total=total_amount,
        )
        return sale

    def test_returns_at_most_five_most_recent_sales(self):
        today = date(2026, 11, 1)
        for day_offset in range(7):
            self._create_sale(today - timedelta(days=day_offset))

        response = self.client.get('/api/v1/sales/recent/')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['success'])
        data = response.data['data']
        self.assertEqual(len(data), 5)
        expected_invoices = [
            f'INV-{(today - timedelta(days=day_offset)).isoformat()}-100.00'
            for day_offset in range(5)
        ]
        self.assertEqual(
            [order['invoice_number'] for order in data],
            expected_invoices,
        )

    def test_order_fields_match_sale_customer_and_items(self):
        sale = self._create_sale(
            date(2026, 11, 1), total_amount=Decimal('250.00')
        )

        response = self.client.get('/api/v1/sales/recent/')

        self.assertEqual(response.status_code, 200)
        order = response.data['data'][0]
        self.assertEqual(order['invoice_number'], sale.invoice_number)
        self.assertEqual(order['customer_name'], 'Jane Doe')
        self.assertEqual(order['status'], SaleStatus.PENDING)
        self.assertEqual(order['total'], '250.00')
        self.assertEqual(order['items'], [{
            'id': self.product.id,
            'slug': self.product.slug,
            'name': self.product.name,
        }])

    def test_excludes_inactive_sales(self):
        self._create_sale(date(2026, 11, 1), is_active=False)

        response = self.client.get('/api/v1/sales/recent/')

        self.assertEqual(response.data['data'], [])


    def test_service_returns_the_payload_without_the_envelope(self):
        sale = self._create_sale(
            date(2026, 11, 1), total_amount=Decimal('250.00')
        )

        orders = get_recent_orders()

        self.assertEqual(orders, [{
            'invoice_number': sale.invoice_number,
            'customer_name': 'Jane Doe',
            'items': [{
                'id': self.product.id,
                'slug': self.product.slug,
                'name': self.product.name,
            }],
            'status': SaleStatus.PENDING,
            'total': Decimal('250.00'),
        }])

    def test_service_honours_the_limit_and_skips_inactive_sales(self):
        today = date(2026, 11, 1)
        for day_offset in range(4):
            self._create_sale(today - timedelta(days=day_offset))
        self._create_sale(
            today + timedelta(days=1), is_active=False
        )

        orders = get_recent_orders(limit=2)

        self.assertEqual(
            [order['invoice_number'] for order in orders],
            [
                f'INV-{(today - timedelta(days=offset)).isoformat()}-100.00'
                for offset in range(2)
            ],
        )

    def test_service_loads_orders_in_a_fixed_number_of_queries(self):
        for day_offset in range(5):
            self._create_sale(date(2026, 11, 1) - timedelta(days=day_offset))

        with CaptureQueriesContext(connection) as queries:
            get_recent_orders()

        # sales (+ customer, user), items, variants, products
        self.assertEqual(len(queries), 4)


class ImportOrdersCommandTests(TestCase):
    """import_orders: resources/orders.json -> Sale/SaleItem (issue #747)."""

    def setUp(self):
        self.registered_user = User.objects.create_user(
            username='registered@example.com',
            email='registered@example.com',
            password='testpass123',
            legacy_id=501,
            role='CUSTOMER',
        )
        CustomerProfile.objects.create(
            user=self.registered_user, customer_type='WEBSITE',
        )

        self.existing_user = User.objects.create_user(
            username='guest-match@example.com',
            email='guest-match@example.com',
            password='testpass123',
            role='CUSTOMER',
        )
        self.existing_profile = CustomerProfile.objects.create(
            user=self.existing_user, customer_type='WEBSITE',
        )

        product = Product.objects.create(
            name='Imported Test Product',
            slug='imported-test-product',
            legacy_id=9001,
            current_selling_price=Decimal('100.00'),
        )
        self.variant = ProductVariant.objects.create(
            product=product, sku='IMP-001',
        )

        PaymentMethod.objects.get_or_create(
            code='COD', defaults={'name': 'Cash on Delivery'},
        )

        self.orders = [
            {
                "legacy_id": 1001,
                "status": "wc-completed",
                "total_amount": "200.00",
                "tax_amount": "0",
                "shipping_amount": "0",
                "discount_amount": "0",
                "customer_id": 501,
                "billing_email": "registered@example.com",
                "date_created_gmt": "2024-01-10T10:00:00",
                "date_paid_gmt": "2024-01-10T10:05:00",
                "payment_method": "cod",
                "billing_address": {
                    "first_name": "Reg", "last_name": "User", "phone": "",
                },
                "shipping_address": None,
                "items": [{
                    "product_id": 9001, "quantity": 2,
                    "unit_price": "100.00", "line_total": "200.00",
                }],
            },
            {
                "legacy_id": 1002,
                "status": "wc-processing",
                "total_amount": "100.00",
                "tax_amount": "0",
                "shipping_amount": "0",
                "discount_amount": "0",
                "customer_id": 0,
                "billing_email": "guest-match@example.com",
                "date_created_gmt": "2024-02-01T09:00:00",
                "date_paid_gmt": None,
                "payment_method": "cod",
                "billing_address": {
                    "first_name": "Guest", "last_name": "Match", "phone": "",
                },
                "shipping_address": None,
                "items": [{
                    "product_id": 9001, "quantity": 1,
                    "unit_price": "100.00", "line_total": "100.00",
                }],
            },
            {
                "legacy_id": 1003,
                "status": "wc-cancelled",
                "total_amount": "100.00",
                "tax_amount": "0",
                "shipping_amount": "0",
                "discount_amount": "0",
                "customer_id": 0,
                "billing_email": "brandnew@example.com",
                "date_created_gmt": "2024-03-05T08:00:00",
                "date_paid_gmt": None,
                "payment_method": "cod",
                "billing_address": {
                    "first_name": "Brand", "last_name": "New",
                    "phone": "01712345678",
                },
                "shipping_address": None,
                "items": [{
                    "product_id": 9001, "quantity": 1,
                    "unit_price": "100.00", "line_total": "100.00",
                }],
            },
            {
                "legacy_id": 1004,
                "status": "trash",
                "total_amount": "50.00",
                "tax_amount": "0",
                "shipping_amount": "0",
                "discount_amount": "0",
                "customer_id": 0,
                "billing_email": "badproduct@example.com",
                "date_created_gmt": "2024-04-01T08:00:00",
                "date_paid_gmt": None,
                "payment_method": "sslcommerz",
                "billing_address": {"first_name": "Bad", "last_name": "P"},
                "shipping_address": None,
                "items": [{
                    "product_id": 9999, "quantity": 1,
                    "unit_price": "50.00", "line_total": "50.00",
                }],
            },
        ]

    def _write_orders_file(self, orders):
        tmp = tempfile.NamedTemporaryFile(
            mode='w', suffix='.json', delete=False,
        )
        json.dump(orders, tmp)
        tmp.close()
        return tmp.name

    def test_imports_registered_guest_match_and_new_guest(self):
        path = self._write_orders_file(self.orders)

        call_command('import_orders', path)

        self.assertEqual(Sale.objects.count(), 3)

        registered_sale = Sale.objects.get(legacy_id=1001)
        self.assertEqual(
            registered_sale.customer.user_id, self.registered_user.pk,
        )
        self.assertEqual(registered_sale.status, SaleStatus.DELIVERED)
        self.assertEqual(
            registered_sale.payment_status, PaymentStatus.COLLECTED,
        )
        self.assertEqual(registered_sale.created_at.date(), date(2024, 1, 10))

        matched_sale = Sale.objects.get(legacy_id=1002)
        self.assertEqual(matched_sale.customer_id, self.existing_profile.pk)
        self.assertEqual(
            User.objects.filter(email='guest-match@example.com').count(), 1,
        )

        new_sale = Sale.objects.get(legacy_id=1003)
        self.assertEqual(new_sale.status, SaleStatus.CANCELLED)
        new_user = new_sale.customer.user
        self.assertEqual(new_user.email, 'brandnew@example.com')
        self.assertEqual(new_user.phone, '+8801712345678')
        self.assertFalse(new_user.has_usable_password())
        self.assertEqual(new_user.date_joined.date(), date(2024, 3, 5))

        self.assertFalse(Sale.objects.filter(legacy_id=1004).exists())

    def test_rerun_is_idempotent(self):
        path = self._write_orders_file(self.orders)
        call_command('import_orders', path)
        self.assertEqual(Sale.objects.count(), 3)

        call_command('import_orders', path)
        self.assertEqual(Sale.objects.count(), 3)

    def test_dry_run_commits_nothing(self):
        path = self._write_orders_file(self.orders)
        call_command('import_orders', path, dry_run=True)
        self.assertEqual(Sale.objects.count(), 0)
        self.assertEqual(
            User.objects.filter(email='brandnew@example.com').count(), 0,
        )


class SaleInvoicePdfTests(APITestCase):
    """GET /sales/{id}/invoice/ and GET /orders/{id}/invoice/ (#928)."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username='inv-staff', email='inv-staff@example.com',
            password='test-pass-123', role='STAFF',
        )
        self.customer_user = User.objects.create_user(
            username='inv-cust', email='inv-cust@example.com',
            password='test-pass-123', role='CUSTOMER',
            first_name='Rina', last_name='Akter',
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user,
        )
        self.other_user = User.objects.create_user(
            username='inv-other', email='inv-other@example.com',
            password='test-pass-123', role='CUSTOMER',
        )
        CustomerProfile.objects.create(user=self.other_user)
        self.product = Product.objects.create(
            name='Invoice Widget', current_selling_price=Decimal('100.00'),
        )
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='INV-SKU-1',
        )
        self.method = PaymentMethod.objects.get_or_create(
            code='COD', defaults={'name': 'Cash on Delivery'},
        )[0]

    def _sale(self, status=SaleStatus.PENDING, items=1, **extra):
        data = dict(
            customer=self.customer,
            payment_method=self.method,
            sale_date=date(2026, 12, 20),
            channel=Sale.SaleChannel.WEBSITE,
            status=status,
            payment_status=PaymentStatus.UNPAID,
            subtotal_amount=Decimal('200.00'),
            discount_amount=Decimal('10.00'),
            tax_amount=Decimal('0.00'),
            shipping_amount=Decimal('60.00'),
            total_amount=Decimal('250.00'),
            shipping_address_snapshot={
                'first_name': 'Rina', 'last_name': 'Akter',
                'address_1': '12 Lake Road', 'city': 'Dhaka',
                'postcode': '1205', 'country': 'BD',
                'phone': '+8801712345678',
            },
            shipping_method_snapshot={'name': 'Standard'},
            notes='STAFF-ONLY-NOTE',
            invoice_number=f'INV-T-{uuid.uuid4().hex[:8]}',
            created_by=self.staff, updated_by=self.staff,
        )
        data.update(extra)
        sale = Sale.objects.create(**data)
        for index in range(items):
            variant = self.variant if index == 0 else (
                ProductVariant.objects.create(
                    product=self.product, sku=f'INV-SKU-X{index}',
                )
            )
            SaleItem.objects.create(
                sale=sale, product_variant=variant, quantity=2,
                unit_price=Decimal('100.00'),
                line_total=Decimal('200.00'),
            )
        return sale

    @staticmethod
    def _text(content):
        """The text printed on every page of a PDF, one line per row."""
        from io import BytesIO

        from pypdf import PdfReader
        text = '\n'.join(
            page.extract_text() for page in PdfReader(BytesIO(content)).pages
        )
        # Shaped Indic glyphs extract with stray control characters.
        return ''.join(c for c in text if c == '\n' or ord(c) >= 32)

    @staticmethod
    def _pdf_title(content):
        from io import BytesIO

        from pypdf import PdfReader
        return PdfReader(BytesIO(content)).metadata.title

    def _staff_url(self, sale):
        return f'/api/v1/sales/{sale.pk}/invoice/'

    def _customer_url(self, sale):
        return f'/api/v1/orders/{sale.pk}/invoice/'

    def test_customer_gets_own_invoice(self):
        sale = self._sale(status=SaleStatus.DELIVERED)
        self.client.force_authenticate(self.customer_user)
        response = self.client.get(self._customer_url(sale))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn(
            f'filename="{sale.invoice_number}.pdf"',
            response['Content-Disposition'],
        )
        self.assertTrue(response.content.startswith(b'%PDF'))
        text = self._text(response.content)
        self.assertIn('Invoice Widget', text)
        self.assertIn('INV-SKU-1', text)
        self.assertIn('12 Lake Road', text)
        self.assertIn(sale.invoice_number, text)
        self.assertIn('Same as shipping address', text)

    def test_other_customer_gets_404(self):
        sale = self._sale()
        self.client.force_authenticate(self.other_user)
        self.assertEqual(
            self.client.get(self._customer_url(sale)).status_code, 404,
        )

    def test_anonymous_is_refused(self):
        sale = self._sale()
        self.assertEqual(
            self.client.get(self._customer_url(sale)).status_code, 401,
        )
        self.assertEqual(
            self.client.get(self._staff_url(sale)).status_code, 401,
        )

    def test_staff_needs_view_sale(self):
        sale = self._sale()
        self.client.force_authenticate(self.staff)
        self.assertEqual(
            self.client.get(self._staff_url(sale)).status_code, 403,
        )
        grant(self.staff, 'view_sale')
        self.client.force_authenticate(User.objects.get(pk=self.staff.pk))
        response = self.client.get(self._staff_url(sale))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')

    # --- Packing slip (#940) -------------------------------------------

    def _slip_url(self, sale):
        return f'/api/v1/sales/{sale.pk}/packing-slip/'

    def _slip_text(self, sale):
        grant(self.staff, 'view_sale')
        self.client.force_authenticate(User.objects.get(pk=self.staff.pk))
        response = self.client.get(self._slip_url(sale))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        return response, self._text(response.content)

    def test_packing_slip_needs_view_sale_and_refuses_customers(self):
        sale = self._sale()
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(self._slip_url(sale)).status_code,
                         403)
        self.client.force_authenticate(self.customer_user)
        self.assertEqual(self.client.get(self._slip_url(sale)).status_code,
                         403)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self._slip_url(sale)).status_code,
                         401)

    def test_packing_slip_lists_items_and_ship_to_without_prices(self):
        card = PaymentMethod.objects.create(code='CARD', name='Card')
        sale = self._sale(items=2, payment_method=card)
        response, text = self._slip_text(sale)
        self.assertIn('-packing-slip.pdf', response['Content-Disposition'])
        self.assertEqual(self._pdf_title(response.content),
                         f'Packing Slip {sale.invoice_number}')
        self.assertIn('Rina Akter', text)
        self.assertIn('12 Lake Road', text)
        self.assertIn('+8801712345678', text)
        self.assertIn('INV-SKU-1', text)
        self.assertIn('INV-SKU-X1', text)
        self.assertIn('Total items: 4', text)
        self.assertIn('Standard', text)
        # No prices (not even the total, as the order is not COD), no
        # notes and no invoice wording.
        for forbidden in ('100.00', '200.00', '250.00', '60.00',
                          'Subtotal', 'Discount', 'Tax', 'Bill to',
                          'STAFF-ONLY-NOTE', 'Cash to collect'):
            self.assertNotIn(forbidden, text)

    def test_packing_slip_shows_cash_to_collect_for_unpaid_cod_only(self):
        _, text = self._slip_text(self._sale())
        self.assertIn('Cash to collect: BDT 250.00', text)
        # Only the cash line carries money.
        self.assertNotIn('Subtotal', text)
        self.assertNotIn('100.00', text)

        collected = self._sale(payment_status=PaymentStatus.COLLECTED)
        _, text = self._slip_text(collected)
        self.assertNotIn('Cash to collect', text)

        cancelled = self._sale(status=SaleStatus.CANCELLED)
        _, text = self._slip_text(cancelled)
        self.assertNotIn('Cash to collect', text)
        self.assertIn('Cancelled', text)

    def test_packing_slip_falls_back_to_customer_name_and_phone(self):
        self.customer_user.phone = '+8801799999999'
        self.customer_user.save(update_fields=['phone'])
        sale = self._sale(
            channel=Sale.SaleChannel.WALK_IN,
            shipping_address_snapshot={},
            shipping_method_snapshot={},
        )
        _, text = self._slip_text(sale)
        self.assertIn('Rina Akter', text)
        self.assertIn('Phone: +8801799999999', text)

    def test_packing_slip_prints_bengali(self):
        self.product.name = 'কম্পিউটার র\u200dযাম'
        self.product.save(update_fields=['name'])
        sale = self._sale(shipping_address_snapshot={
            'first_name': 'রিনা', 'last_name': 'আক্তার',
            'address_1': '১২ লেক রোড', 'city': 'ঢাকা',
            'postcode': '1205', 'country': 'বাংলাদেশ',
            'phone': '+8801712345678',
        })
        response, _ = self._slip_text(sale)
        self.assertTrue(response.content.startswith(b'%PDF'))

    @override_settings(INVOICE_COMPANY_NAME='Env Shop')
    def test_packing_slip_uses_the_company_settings_name(self):
        from meta_api.models import CompanySettings

        CompanySettings.objects.create(name='Best Computer Hub')
        _, text = self._slip_text(self._sale())
        self.assertIn('Best Computer Hub', text)
        self.assertNotIn('Env Shop', text)

    def test_customer_cannot_use_staff_endpoint(self):
        sale = self._sale()
        self.client.force_authenticate(self.customer_user)
        self.assertEqual(
            self.client.get(self._staff_url(sale)).status_code, 403,
        )

    def test_title_follows_status(self):
        self.client.force_authenticate(self.customer_user)
        expected = {
            SaleStatus.PENDING: 'Order Summary',
            SaleStatus.CANCELLED: 'Order Summary',
            SaleStatus.CONFIRMED: 'Invoice',
            SaleStatus.DELIVERED: 'Invoice',
            SaleStatus.RETURNED: 'Invoice',
        }
        for status, title in expected.items():
            sale = self._sale(status=status)
            content = self.client.get(self._customer_url(sale)).content
            text = self._text(content)
            self.assertTrue(
                self._pdf_title(content).startswith(title), status)
            # The heading is printed, and the other title is not.
            self.assertEqual(
                'Order Summary' in text, title == 'Order Summary', status)
            if title == 'Invoice':
                self.assertRegex(text, r'Invoice\nNumber', status)

    def test_internal_data_is_not_printed(self):
        sale = self._sale()
        self.client.force_authenticate(self.customer_user)
        body = self.client.get(self._customer_url(sale)).content
        self.assertNotIn('STAFF-ONLY-NOTE', self._text(body))

    def test_staff_order_without_snapshots_prints(self):
        sale = self._sale(
            channel=Sale.SaleChannel.WALK_IN,
            shipping_address_snapshot={},
            billing_address_snapshot={},
            shipping_method_snapshot={},
        )
        grant(self.staff, 'view_sale')
        self.client.force_authenticate(User.objects.get(pk=self.staff.pk))
        response = self.client.get(self._staff_url(sale))
        self.assertEqual(response.status_code, 200)
        self.assertIn('Rina Akter', self._text(response.content))

    def test_many_lines_paginate(self):
        sale = self._sale(items=80)
        self.client.force_authenticate(self.customer_user)
        text = self._text(self.client.get(self._customer_url(sale)).content)
        self.assertIn('Page 2', text)
        self.assertIn('INV-SKU-X79', text)

    @override_settings(
        INVOICE_COMPANY_NAME='Acme Shop',
        INVOICE_TAX_ID='BIN-123', INVOICE_TAX_ID_LABEL='BIN',
        INVOICE_LOGO_PATH='/nonexistent/logo.png',
    )
    def test_seller_details_come_from_settings(self):
        sale = self._sale()
        self.client.force_authenticate(self.customer_user)
        response = self.client.get(self._customer_url(sale))
        self.assertEqual(response.status_code, 200)
        text = self._text(response.content)
        self.assertIn('Acme Shop', text)
        self.assertIn('BIN: BIN-123', text)

    @override_settings(INVOICE_COMPANY_NAME='Env Shop', INVOICE_PHONE='111')
    def test_company_settings_override_the_env_values(self):
        from meta_api.models import CompanySettings

        CompanySettings.objects.create(
            name='Best Computer Hub', tax_id_label='BIN', tax_id='BIN-9',
        )
        sale = self._sale()
        self.client.force_authenticate(self.customer_user)
        text = self._text(self.client.get(self._customer_url(sale)).content)
        self.assertIn('Best Computer Hub', text)
        self.assertNotIn('Env Shop', text)
        self.assertIn('BIN: BIN-9', text)
        # A blank database field still falls back to the env value.
        self.assertIn('111', text)

    def test_bengali_text_is_embedded_and_extractable(self):
        user = self.customer_user
        user.first_name, user.last_name = 'রিনা', 'আক্তার'
        user.save(update_fields=['first_name', 'last_name'])
        self.product.name = 'কম্পিউটার র‍্যাম'
        self.product.save(update_fields=['name'])
        sale = self._sale(
            shipping_address_snapshot={
                'first_name': 'রিনা', 'last_name': 'আক্তার',
                'address_1': '১২ লেক রোড', 'city': 'ঢাকা',
                'postcode': '1205', 'country': 'বাংলাদেশ',
            },
        )
        self.client.force_authenticate(self.customer_user)
        response = self.client.get(self._customer_url(sale))
        self.assertEqual(response.status_code, 200)
        text = self._text(response.content)
        self.assertIn('ঢাকা', text)
        self.assertIn('রিনা', text)
        self.assertIn('১২ লেক রোড', text)
        self.assertIn('কম্পিউটার', text)
        # Latin text still prints beside it.
        self.assertIn('INV-SKU-1', text)


class SaleItemImageTests(APITestCase):
    """Staff sale detail items carry `product_image` (#933)."""

    def test_item_product_image_is_null_without_an_image(self):
        staff = User.objects.create_user(
            username='img-staff', email='img-staff@example.com',
            password='test-pass-123', role='STAFF',
        )
        customer = CustomerProfile.objects.create(
            user=User.objects.create_user(
                username='img-cust', email='img-cust@example.com',
                password='test-pass-123', role='CUSTOMER',
            ),
        )
        variant = ProductVariant.objects.create(
            product=Product.objects.create(
                name='Img Product', current_selling_price=Decimal('10.00'),
            ),
            sku='IMG-1',
        )
        sale = Sale.objects.create(
            customer=customer, sale_date=date(2026, 12, 20),
            subtotal_amount=Decimal('10.00'), total_amount=Decimal('10.00'),
            invoice_number='IMG-INV-1',
        )
        SaleItem.objects.create(
            sale=sale, product_variant=variant, quantity=1,
            unit_price=Decimal('10.00'), line_total=Decimal('10.00'),
        )
        self.client.force_authenticate(grant(staff, 'view_sale'))
        response = self.client.get(f'/api/v1/sales/{sale.pk}/')
        self.assertEqual(response.status_code, 200)
        item = response.data['items'][0]
        self.assertIn('product_image', item)
        self.assertIsNone(item['product_image'])
        self.assertEqual(item['product_slug'], variant.product.slug)


class PaymentMethodAuthorizationTests(APITestCase):
    """Payment methods need model permissions, not just authentication."""

    def setUp(self):
        self.customer = User.objects.create_user(
            username='pm-customer', email='pm-customer@example.com',
            password='test-pass-123', role='CUSTOMER')
        self.staff = User.objects.create_user(
            username='pm-staff', email='pm-staff@example.com',
            password='test-pass-123', role='STAFF')
        self.method = PaymentMethod.objects.create(code='PMX', name='PM X')
        self.base = f'/api/v1/payment-methods/{self.method.id}/'

    def test_anonymous_gets_401(self):
        self.assertEqual(
            self.client.get('/api/v1/payment-methods/').status_code, 401)

    def test_customer_cannot_reach_any_endpoint(self):
        self.client.force_authenticate(user=self.customer)
        self.assertEqual(
            self.client.get('/api/v1/payment-methods/').status_code, 403)
        self.assertEqual(self.client.get(self.base).status_code, 403)
        self.assertEqual(
            self.client.post(
                '/api/v1/payment-methods/',
                {'code': 'NEW', 'name': 'New'}, format='json',
            ).status_code, 403)
        self.assertEqual(
            self.client.patch(
                self.base, {'name': 'Hacked'}, format='json').status_code,
            403)
        self.assertEqual(self.client.delete(self.base).status_code, 403)
        self.method.refresh_from_db()
        self.assertEqual(self.method.name, 'PM X')
        self.assertIsNone(self.method.deleted_at)

    def test_view_permission_allows_reads_only(self):
        self.staff = grant(self.staff, 'view_paymentmethod')
        self.client.force_authenticate(user=self.staff)
        self.assertEqual(
            self.client.get('/api/v1/payment-methods/').status_code, 200)
        self.assertEqual(self.client.get(self.base).status_code, 200)
        self.assertEqual(
            self.client.post(
                '/api/v1/payment-methods/',
                {'code': 'NEW', 'name': 'New'}, format='json',
            ).status_code, 403)
        self.assertEqual(
            self.client.patch(
                self.base, {'name': 'X'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete(self.base).status_code, 403)

    def test_model_permissions_allow_writes(self):
        self.staff = grant(
            self.staff, 'view_paymentmethod', 'add_paymentmethod',
            'change_paymentmethod', 'delete_paymentmethod')
        self.client.force_authenticate(user=self.staff)
        created = self.client.post(
            '/api/v1/payment-methods/',
            {'code': 'NEW', 'name': 'New'}, format='json')
        self.assertEqual(created.status_code, 201)
        self.assertEqual(
            self.client.patch(
                self.base, {'name': 'Renamed'}, format='json').status_code,
            200)
        self.assertEqual(self.client.delete(self.base).status_code, 204)


class SaleReportTestBase(APITestCase):
    """Staff user with view_sale, a customer and a sale factory."""

    def setUp(self):
        from sale_api.views.v1.sale import _period_count_windows
        self.windows = _period_count_windows
        staff = User.objects.create_user(
            username='staff-period', email='staff-period@example.com',
            password='test-pass-123', role='STAFF')
        customer_user = User.objects.create_user(
            username='customer-period', email='customer-period@example.com',
            password='test-pass-123', role='CUSTOMER')
        self.customer = CustomerProfile.objects.create(user=customer_user)
        self.staff = grant(staff, 'view_sale')
        self.client.force_authenticate(user=self.staff)
        self.today = timezone.now().date()

    def _sale(self, sale_date, status=SaleStatus.PENDING, is_active=True):
        return Sale.objects.create(
            customer=self.customer, sale_date=sale_date, status=status,
            channel=Sale.SaleChannel.WALK_IN,
            subtotal_amount=Decimal('10.00'), total_amount=Decimal('10.00'),
            is_active=is_active, created_by=self.staff,
            updated_by=self.staff)


class SalePeriodCountsTests(SaleReportTestBase):
    URL = '/api/v1/sales/reports/period-counts/'

    def test_windows_midweek_and_midmonth(self):
        # Wednesday 15 Jan 2025
        w = self.windows(date(2025, 1, 15))
        self.assertEqual(w['today'], (date(2025, 1, 15),) * 2
                         + (date(2025, 1, 14),) * 2)
        self.assertEqual(w['week'], (
            date(2025, 1, 13), date(2025, 1, 15),
            date(2025, 1, 6), date(2025, 1, 8)))
        self.assertEqual(w['month'], (
            date(2025, 1, 1), date(2025, 1, 15),
            date(2024, 12, 1), date(2024, 12, 15)))

    def test_windows_monday_and_short_previous_month(self):
        w = self.windows(date(2025, 3, 31))  # Monday, Feb has 28 days
        self.assertEqual(w['week'], (
            date(2025, 3, 31), date(2025, 3, 31),
            date(2025, 3, 24), date(2025, 3, 24)))
        self.assertEqual(w['month'][2:], (date(2025, 2, 1), date(2025, 2, 28)))

    def test_today_and_yesterday_counts_exclude_cancelled_and_returned(self):
        self._sale(self.today)
        self._sale(self.today, SaleStatus.DELIVERED)
        self._sale(self.today, SaleStatus.CANCELLED)
        self._sale(self.today, SaleStatus.RETURNED)
        self._sale(self.today, is_active=False)
        self._sale(self.today - timedelta(days=1))

        response = self.client.get(self.URL)

        self.assertEqual(response.status_code, 200)
        today = response.data['data']['today']
        self.assertEqual(today['current'], 2)
        self.assertEqual(today['previous'], 1)
        self.assertEqual(today['growth_percentage'], 100.0)
        self.assertGreaterEqual(response.data['data']['month']['current'], 2)

    def test_growth_is_null_when_previous_is_zero(self):
        self._sale(self.today)
        data = self.client.get(self.URL).data['data']
        self.assertEqual(data['today']['previous'], 0)
        self.assertIsNone(data['today']['growth_percentage'])

    def test_requires_view_sale_permission(self):
        self.client.force_authenticate(user=User.objects.create_user(
            username='cust2', email='cust2@example.com',
            password='test-pass-123', role='CUSTOMER'))
        self.assertIn(self.client.get(self.URL).status_code, (401, 403))


class SaleMonthlyOrdersTests(SaleReportTestBase):
    URL = '/api/v1/sales/reports/monthly-orders/'

    def test_twelve_months_count_excludes_cancelled_returned_inactive(self):
        self._sale(self.today)
        self._sale(self.today, SaleStatus.DELIVERED)
        self._sale(self.today, SaleStatus.CANCELLED)
        self._sale(self.today, SaleStatus.RETURNED)
        self._sale(self.today, is_active=False)
        first = self.today.replace(day=1) - timedelta(days=1)
        self._sale(first)  # last day of the previous month

        data = self.client.get(self.URL).data['data']

        trend = data['monthly_trend']
        self.assertEqual(len(trend), 12)
        self.assertEqual(data['period']['months'], 12)
        self.assertEqual(
            trend[-1]['month'], f'{self.today.year}-{self.today.month:02d}')
        self.assertEqual(trend[-1]['count'], 2)
        self.assertEqual(trend[-2]['count'], 1)
        self.assertEqual(sum(row['count'] for row in trend[:-2]), 0)

    def test_older_than_twelve_months_is_left_out(self):
        self._sale(self.today - timedelta(days=400))
        trend = self.client.get(self.URL).data['data']['monthly_trend']
        self.assertEqual(sum(row['count'] for row in trend), 0)

    def test_requires_view_sale_permission(self):
        self.client.force_authenticate(user=User.objects.create_user(
            username='cust3', email='cust3@example.com',
            password='test-pass-123', role='CUSTOMER'))
        self.assertIn(self.client.get(self.URL).status_code, (401, 403))
