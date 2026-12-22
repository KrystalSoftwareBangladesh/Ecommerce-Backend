# analytics_api/tests.py
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from analytics_api.models import VisitorHeartbeat
from analytics_api.services import get_live_visitor_count, record_heartbeat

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
