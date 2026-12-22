# analytics_api/tests.py
from datetime import timedelta
import sys
from types import ModuleType
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from analytics_api.models import VisitorHeartbeat
from analytics_api.services import get_live_visitor_count, record_heartbeat
from analytics_api.services.ga4 import _fetch_report

User = get_user_model()


class VisitorHeartbeatServiceTests(TestCase):
    def test_record_heartbeat_creates_then_updates(self):
        record_heartbeat('session-1')
        self.assertEqual(VisitorHeartbeat.objects.count(), 1)
        first_seen = VisitorHeartbeat.objects.get(
            session_id='session-1'
        ).updated_at

        record_heartbeat('session-1')
        self.assertEqual(VisitorHeartbeat.objects.count(), 1)
        self.assertGreaterEqual(
            VisitorHeartbeat.objects.get(session_id='session-1').updated_at,
            first_seen,
        )

    def test_live_visitor_count_excludes_stale_sessions(self):
        now = timezone.now()
        VisitorHeartbeat.objects.create(session_id='fresh')
        stale = VisitorHeartbeat.objects.create(session_id='stale')
        VisitorHeartbeat.objects.filter(pk=stale.pk).update(
            updated_at=now - timedelta(seconds=200)
        )

        result = get_live_visitor_count(now=now)
        self.assertEqual(result['count'], 1)


class AnalyticsApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email='staff@example.com',
            username='staff',
            password='pass1234',
            is_staff=True,
        )
        self.user.user_permissions.add(
            Permission.objects.get(codename='view_analytics_report')
        )
        self.customer = User.objects.create_user(
            email='customer@example.com',
            username='customer',
            password='pass1234',
        )
        self.client = APIClient()

    def test_reports_refuse_a_customer_account(self):
        self.client.force_authenticate(user=self.customer)
        for url in (
            '/api/v1/analytics/live-visitors/',
            '/api/v1/analytics/traffic/',
        ):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_reports_refuse_staff_without_the_permission(self):
        other = User.objects.create_user(
            email='nopermission@example.com',
            username='nopermission',
            password='pass1234',
            is_staff=True,
        )
        self.client.force_authenticate(user=other)
        resp = self.client.get('/api/v1/analytics/live-visitors/')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_heartbeat_is_public_and_upserts(self):
        resp = self.client.post(
            '/api/v1/analytics/heartbeat/',
            {'session_id': 'anon-session'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertTrue(
            VisitorHeartbeat.objects.filter(
                session_id='anon-session'
            ).exists()
        )

    def test_heartbeat_requires_session_id(self):
        resp = self.client.post(
            '/api/v1/analytics/heartbeat/', {}, format='json'
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_live_visitors_requires_authentication(self):
        resp = self.client.get('/api/v1/analytics/live-visitors/')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_live_visitors_counts_recent_sessions(self):
        VisitorHeartbeat.objects.create(session_id='recent')
        self.client.force_authenticate(user=self.user)

        resp = self.client.get('/api/v1/analytics/live-visitors/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['data']['count'], 1)

    @override_settings(GA4_PROPERTY_ID='', GA4_CREDENTIALS_PATH='')
    def test_traffic_report_not_configured(self):
        self.client.force_authenticate(user=self.user)

        resp = self.client.get('/api/v1/analytics/traffic/')
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertFalse(resp.data['data']['configured'])
        self.assertEqual(resp.data['data']['channels'], [])

    @override_settings(
        GA4_PROPERTY_ID='123456789',
        GA4_CREDENTIALS_PATH='/tmp/fake-ga4-key.json',
    )
    @patch('analytics_api.services.ga4._fetch_report')
    def test_traffic_report_configured_uses_fetched_data(self, mock_fetch):
        mock_fetch.return_value = {
            'configured': True,
            'error': None,
            'period': {
                'days': 30,
                'start_date': timezone.now().date(),
                'end_date': timezone.now().date(),
            },
            'total_sessions': 42,
            'conversion_rate': 5.5,
            'channels': [{'channel': 'Organic Search', 'sessions': 20}],
            'countries': [{'country': 'Bangladesh', 'sessions': 30}],
        }
        self.client.force_authenticate(user=self.user)

        resp = self.client.get('/api/v1/analytics/traffic/')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data['data']['configured'])
        self.assertEqual(resp.data['data']['total_sessions'], 42)
        mock_fetch.assert_called_once()


@override_settings(
    GA4_PROPERTY_ID='123456789',
    GA4_CREDENTIALS_PATH='/etc/ga4/configured-key.json',
)
class Ga4CredentialsTests(TestCase):
    """The configured key path wins over GOOGLE_APPLICATION_CREDENTIALS."""

    def test_client_gets_credentials_from_the_configured_path(self):
        client_class = MagicMock()
        client_class.return_value.run_report.return_value.rows = []
        from_file = MagicMock(return_value='configured-credentials')

        data_v1beta = ModuleType('google.analytics.data_v1beta')
        data_v1beta.BetaAnalyticsDataClient = client_class
        types_module = ModuleType('google.analytics.data_v1beta.types')
        for name in ('DateRange', 'Dimension', 'Metric', 'RunReportRequest'):
            setattr(types_module, name, MagicMock())
        data_v1beta.types = types_module
        oauth2 = ModuleType('google.oauth2')
        service_account = ModuleType('google.oauth2.service_account')
        service_account.Credentials = MagicMock(
            from_service_account_file=from_file
        )
        oauth2.service_account = service_account

        fake_modules = {
            'google': ModuleType('google'),
            'google.analytics': ModuleType('google.analytics'),
            'google.analytics.data_v1beta': data_v1beta,
            'google.analytics.data_v1beta.types': types_module,
            'google.oauth2': oauth2,
            'google.oauth2.service_account': service_account,
        }
        today = timezone.now().date()
        with patch.dict(sys.modules, fake_modules), patch.dict(
            'os.environ',
            {'GOOGLE_APPLICATION_CREDENTIALS': '/other/exported-key.json'},
        ):
            _fetch_report(30, today, today)

        self.assertEqual(
            from_file.call_args.args[0], '/etc/ga4/configured-key.json'
        )
        client_class.assert_called_once_with(
            credentials='configured-credentials'
        )
