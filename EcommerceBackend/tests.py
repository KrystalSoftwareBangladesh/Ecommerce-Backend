# EcommerceBackend/tests.py
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from request_log_api.models import RequestLog


class HealthEndpointTests(TestCase):
    """GET /health (issue #806): liveness + database check."""

    def setUp(self):
        self.client = APIClient()

    def test_health_returns_ok_for_anonymous_callers(self):
        response = self.client.get('/health')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        self.assertEqual(response.json()['checks'], {'database': 'ok'})

    def test_health_answers_with_and_without_trailing_slash(self):
        for url in ('/health', '/health/'):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['status'], 'ok')

    @patch('EcommerceBackend.health.connection')
    def test_health_reports_unavailable_when_database_fails(
        self, mock_connection
    ):
        mock_connection.cursor.side_effect = Exception('database down')

        response = self.client.get('/health')

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['status'], 'unavailable')
        self.assertEqual(
            response.json()['checks'], {'database': 'failing'}
        )

    def test_health_is_not_request_logged(self):
        # The exclusion is specific: ordinary traffic is still logged.
        self.client.get('/api/v1/products/')

        self.client.get('/health')
        self.client.get('/health/')

        self.assertFalse(
            RequestLog.objects.filter(request_path='/health').exists()
        )
        self.assertTrue(
            RequestLog.objects.filter(
                request_path='/api/v1/products/'
            ).exists()
        )

    def test_health_is_absent_from_the_openapi_schema(self):
        response = self.client.get('/schema/')

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'/health', response.content)
