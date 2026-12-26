from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Permission
from django.utils.dateparse import parse_datetime
from rest_framework.test import APITestCase

from account_api.models import AccountType, ChartOfAccount
from transaction_api.models import (
    AccountingTransaction,
    TransactionStatus,
    TransactionType,
)
from transaction_api.services import create_transaction
from user_api.models import User


class AccountingTransactionApiTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='transaction-staff',
            email='transaction-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.client.force_authenticate(user=self.user)
        self.user.user_permissions.add(*Permission.objects.filter(
            codename__in=[
                'view_accountingtransaction',
                'add_accountingtransaction',
                'change_accountingtransaction',
                'delete_accountingtransaction',
            ],
        ))
        self.cash_account = ChartOfAccount.objects.create(
            name='Cash',
            account_type=AccountType.ASSET,
            created_by=self.user,
            updated_by=self.user,
        )
        self.sales_account = ChartOfAccount.objects.create(
            name='Sales Income',
            account_type=AccountType.REVENUE,
            created_by=self.user,
            updated_by=self.user,
        )
        self.expense_account = ChartOfAccount.objects.create(
            name='Office Expense',
            account_type=AccountType.EXPENSE,
            created_by=self.user,
            updated_by=self.user,
        )
        self.misc_expense_account = ChartOfAccount.objects.create(
            name='Utilities Expense',
            account_type=AccountType.EXPENSE,
            created_by=self.user,
            updated_by=self.user,
        )
        self.payable_account = ChartOfAccount.objects.create(
            name='Accounts Payable',
            account_type=AccountType.LIABILITY,
            created_by=self.user,
            updated_by=self.user,
        )

    def _lines(self, debit_account, credit_account):
        return [
            {
                'account_id': debit_account.id,
                'description': 'Debit line',
                'debit_amount': '100.00',
                'credit_amount': '0.00',
            },
            {
                'account_id': credit_account.id,
                'description': 'Credit line',
                'debit_amount': '0.00',
                'credit_amount': '100.00',
            },
        ]

    def test_create_defaults_transaction_type_to_journal(self):
        response = self.client.post(
            '/api/v1/transactions/',
            {
                'transaction_date': '2026-03-15',
                'reference': 'TXN-DEFAULT',
                'description': 'Default type transaction',
                'lines': self._lines(self.cash_account, self.sales_account),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data['transaction_type'],
            TransactionType.JOURNAL,
        )
        self.assertEqual(response.data['status'], TransactionStatus.DRAFT)

    def test_create_accepts_explicit_transaction_type(self):
        response = self.client.post(
            '/api/v1/transactions/',
            {
                'transaction_date': '2026-03-15',
                'transaction_type': TransactionType.PAYMENT,
                'reference': 'TXN-PAYMENT',
                'description': 'Payment transaction',
                'lines': self._lines(self.expense_account, self.cash_account),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data['transaction_type'],
            TransactionType.PAYMENT,
        )

    def test_create_accepts_investment_transaction_type(self):
        response = self.client.post(
            '/api/v1/transactions/',
            {
                'transaction_date': '2026-03-15',
                'transaction_type': TransactionType.INVESTMENT,
                'reference': 'TXN-INVESTMENT',
                'description': 'Owner capital introduced',
                'lines': self._lines(self.cash_account, self.sales_account),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data['transaction_type'],
            TransactionType.INVESTMENT,
        )

    def test_create_accepts_owner_withdrawal_transaction_type(self):
        response = self.client.post(
            '/api/v1/transactions/',
            {
                'transaction_date': '2026-03-15',
                'transaction_type': TransactionType.OWNER_WITHDRAWAL,
                'reference': 'TXN-OWNER-WITHDRAWAL',
                'description': 'Owner cash withdrawal',
                'lines': self._lines(self.expense_account, self.cash_account),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data['transaction_type'],
            TransactionType.OWNER_WITHDRAWAL,
        )

    def test_create_generates_transaction_datetime_when_not_provided(self):
        response = self.client.post(
            '/api/v1/transactions/',
            {
                'transaction_date': '2026-03-15',
                'reference': 'TXN-AUTO-DATETIME',
                'description': 'Transaction with generated datetime',
                'lines': self._lines(self.cash_account, self.sales_account),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertIsNotNone(response.data['transaction_datetime'])
        transaction_datetime = parse_datetime(
            response.data['transaction_datetime'],
        )
        self.assertIsNotNone(transaction_datetime)
        self.assertEqual(
            transaction_datetime.date(),
            date(2026, 3, 15),
        )

    def test_create_accepts_transaction_datetime(self):
        response = self.client.post(
            '/api/v1/transactions/',
            {
                'transaction_date': '2026-03-15',
                'transaction_datetime': '2026-03-15T14:30:00Z',
                'reference': 'TXN-DATETIME',
                'description': 'Transaction with time',
                'lines': self._lines(self.cash_account, self.sales_account),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data['transaction_datetime'],
            '2026-03-15T14:30:00Z',
        )

    def test_partial_update_allows_changing_transaction_type_for_draft(self):
        transaction = create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'transaction_type': TransactionType.JOURNAL,
                'reference': 'TXN-UPDATE',
                'description': 'Editable transaction',
                'lines': [
                    {
                        'account': self.cash_account,
                        'debit_amount': Decimal('100.00'),
                        'credit_amount': Decimal('0.00'),
                    },
                    {
                        'account': self.sales_account,
                        'debit_amount': Decimal('0.00'),
                        'credit_amount': Decimal('100.00'),
                    },
                ],
            },
        )

        response = self.client.patch(
            f'/api/v1/transactions/{transaction.id}/',
            {'transaction_type': TransactionType.RECEIPT},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['transaction_type'],
            TransactionType.RECEIPT,
        )

    def test_partial_update_allows_changing_transaction_datetime_for_draft(self):
        transaction = create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'reference': 'TXN-DATETIME-UPDATE',
                'description': 'Editable transaction datetime',
                'lines': [
                    {
                        'account': self.cash_account,
                        'debit_amount': Decimal('100.00'),
                        'credit_amount': Decimal('0.00'),
                    },
                    {
                        'account': self.sales_account,
                        'debit_amount': Decimal('0.00'),
                        'credit_amount': Decimal('100.00'),
                    },
                ],
            },
        )

        response = self.client.patch(
            f'/api/v1/transactions/{transaction.id}/',
            {'transaction_datetime': '2026-03-15T16:45:00Z'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data['transaction_datetime'],
            '2026-03-15T16:45:00Z',
        )

    def test_partial_update_regenerates_datetime_when_date_changes(self):
        transaction = create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'reference': 'TXN-DATE-UPDATE',
                'description': 'Editable transaction date',
                'lines': [
                    {
                        'account': self.cash_account,
                        'debit_amount': Decimal('100.00'),
                        'credit_amount': Decimal('0.00'),
                    },
                    {
                        'account': self.sales_account,
                        'debit_amount': Decimal('0.00'),
                        'credit_amount': Decimal('100.00'),
                    },
                ],
            },
        )

        previous_datetime = transaction.transaction_datetime

        response = self.client.patch(
            f'/api/v1/transactions/{transaction.id}/',
            {'transaction_date': '2026-03-18'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        updated_datetime = parse_datetime(
            response.data['transaction_datetime'],
        )
        self.assertIsNotNone(updated_datetime)
        self.assertEqual(updated_datetime.date(), date(2026, 3, 18))
        self.assertNotEqual(updated_datetime, previous_datetime)

    def test_list_defaults_to_transaction_datetime_descending(self):
        earlier_transaction = create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'transaction_datetime': parse_datetime('2026-03-15T08:00:00Z'),
                'reference': 'TXN-EARLIER',
                'description': 'Earlier transaction',
                'lines': self._lines(self.cash_account, self.sales_account),
            },
        )
        later_transaction = create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'transaction_datetime': parse_datetime('2026-03-15T18:00:00Z'),
                'reference': 'TXN-LATER',
                'description': 'Later transaction',
                'lines': self._lines(self.cash_account, self.sales_account),
            },
        )

        response = self.client.get('/api/v1/transactions/')

        self.assertEqual(response.status_code, 200)
        returned_ids = [item['id'] for item in response.data['results'][:2]]
        self.assertEqual(
            returned_ids,
            [later_transaction.id, earlier_transaction.id],
        )

    def test_list_includes_account_summaries_without_lines(self):
        transaction = create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'transaction_datetime': parse_datetime('2026-03-15T11:30:00Z'),
                'transaction_type': TransactionType.JOURNAL,
                'reference': 'TXN-SUMMARY',
                'description': 'Transaction with multiple lines',
                'lines': [
                    {
                        'account': self.expense_account,
                        'debit_amount': Decimal('80.00'),
                        'credit_amount': Decimal('0.00'),
                    },
                    {
                        'account': self.misc_expense_account,
                        'debit_amount': Decimal('20.00'),
                        'credit_amount': Decimal('0.00'),
                    },
                    {
                        'account': self.cash_account,
                        'debit_amount': Decimal('0.00'),
                        'credit_amount': Decimal('70.00'),
                    },
                    {
                        'account': self.payable_account,
                        'debit_amount': Decimal('0.00'),
                        'credit_amount': Decimal('30.00'),
                    },
                ],
            },
        )

        response = self.client.get('/api/v1/transactions/')

        self.assertEqual(response.status_code, 200)
        result = next(
            item
            for item in response.data['results']
            if item['id'] == transaction.id
        )
        self.assertEqual(result['total_debit'], '100.00')
        self.assertEqual(result['total_credit'], '100.00')
        self.assertEqual(
            result['primary_debit_account'],
            {
                'id': self.expense_account.id,
                'code': self.expense_account.code,
                'name': self.expense_account.name,
            },
        )
        self.assertEqual(
            result['primary_credit_account'],
            {
                'id': self.cash_account.id,
                'code': self.cash_account.code,
                'name': self.cash_account.name,
            },
        )
        self.assertEqual(result['debit_line_count'], 2)
        self.assertEqual(result['credit_line_count'], 2)
        self.assertNotIn('lines', result)

    def test_list_filters_by_transaction_type(self):
        payment = create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'transaction_type': TransactionType.PAYMENT,
                'reference': 'TXN-FILTER-1',
                'description': 'Payment transaction',
                'lines': [
                    {
                        'account': self.expense_account,
                        'debit_amount': Decimal('50.00'),
                        'credit_amount': Decimal('0.00'),
                    },
                    {
                        'account': self.cash_account,
                        'debit_amount': Decimal('0.00'),
                        'credit_amount': Decimal('50.00'),
                    },
                ],
            },
        )
        create_transaction(
            self.user,
            {
                'transaction_date': date(2026, 3, 15),
                'transaction_type': TransactionType.RECEIPT,
                'reference': 'TXN-FILTER-2',
                'description': 'Receipt transaction',
                'lines': [
                    {
                        'account': self.cash_account,
                        'debit_amount': Decimal('75.00'),
                        'credit_amount': Decimal('0.00'),
                    },
                    {
                        'account': self.sales_account,
                        'debit_amount': Decimal('0.00'),
                        'credit_amount': Decimal('75.00'),
                    },
                ],
            },
        )

        response = self.client.get(
            '/api/v1/transactions/',
            {'transaction_type': TransactionType.PAYMENT},
        )

        self.assertEqual(response.status_code, 200)
        returned_ids = {item['id'] for item in response.data['results']}
        self.assertEqual(returned_ids, {payment.id})

    def test_types_endpoint_returns_frontend_contract(self):
        response = self.client.get('/api/v1/transactions/types/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['default'], TransactionType.JOURNAL)
        self.assertEqual(
            [item['value'] for item in response.data['types']],
            [value for value, _ in TransactionType.choices],
        )


class AccountingTransactionAuthorizationTests(APITestCase):
    """Transactions need model permissions, not just authentication."""

    def setUp(self):
        self.customer = User.objects.create_user(
            username='txn-customer',
            email='txn-customer@example.com',
            password='test-pass-123',
            role='CUSTOMER',
        )
        self.staff = User.objects.create_user(
            username='txn-viewer',
            email='txn-viewer@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.transaction = AccountingTransaction.objects.create(
            transaction_type=TransactionType.JOURNAL,
            transaction_date=date(2026, 12, 1),
            description='Auth check',
        )
        self.url = '/api/v1/transactions/'
        self.detail = f'{self.url}{self.transaction.id}/'

    def _grant(self, *codenames):
        self.staff.user_permissions.add(
            *Permission.objects.filter(codename__in=codenames)
        )

    def test_anonymous_gets_401(self):
        self.assertEqual(self.client.get(self.url).status_code, 401)

    def test_customer_cannot_reach_any_transaction_endpoint(self):
        self.client.force_authenticate(user=self.customer)
        for path in (
            self.url, self.detail, self.url + 'statuses/',
            self.url + 'types/',
        ):
            self.assertEqual(self.client.get(path).status_code, 403, path)
        self.assertEqual(
            self.client.post(self.url, {}, format='json').status_code, 403)
        self.assertEqual(
            self.client.patch(self.detail, {}, format='json').status_code,
            403)
        self.assertEqual(self.client.delete(self.detail).status_code, 403)
        self.assertEqual(
            self.client.post(self.detail + 'post/', {}, format='json')
            .status_code, 403)

    def test_view_permission_allows_reads_only(self):
        self._grant('view_accountingtransaction')
        self.client.force_authenticate(user=self.staff)
        for path in (
            self.url, self.detail, self.url + 'statuses/',
            self.url + 'types/',
        ):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.delete(self.detail).status_code, 403)
        self.assertEqual(
            self.client.post(self.detail + 'post/', {}, format='json')
            .status_code, 403)

    def test_posting_needs_change_permission(self):
        self._grant(
            'view_accountingtransaction',
            'add_accountingtransaction',
            'delete_accountingtransaction',
        )
        self.client.force_authenticate(user=self.staff)
        self.assertEqual(
            self.client.post(self.detail + 'post/', {}, format='json')
            .status_code, 403)
        self._grant('change_accountingtransaction')
        staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=staff)
        # Permission passes; the posting rules answer (not 403).
        self.assertNotEqual(
            self.client.post(self.detail + 'post/', {}, format='json')
            .status_code, 403)

    def test_delete_permission_allows_deleting_a_draft(self):
        self._grant('delete_accountingtransaction', 'view_accountingtransaction')
        self.client.force_authenticate(user=self.staff)
        self.assertEqual(self.client.delete(self.detail).status_code, 204)
