# sms_api/tests.py
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.utils import timezone

import requests

from rest_framework import status
from rest_framework.test import APIClient

from user_api.models import User

from sms_api.constants import SmsStatus, SmsType
from sms_api.models import SmsLog
from sms_api.providers import SmsDeliveryError, get_provider
from sms_api.providers.songbird import (
    SongbirdSmsProvider,
    to_songbird_number,
)
from sms_api.services import SmsService, recover_stale_sms_logs
from sms_api.tasks import send_sms_task


DELAY = "sms_api.tasks.send_sms_task.delay"
POST = "sms_api.providers.songbird.requests.post"

SONGBIRD = dict(
    SONGBIRD_SMS_BASE_URL="http://gateway.test:8746/",
    SONGBIRD_SMS_API_KEY="test-api-key",
    SONGBIRD_SMS_SECRET_KEY="test-secret-key",
    SONGBIRD_SMS_CALLER_ID="TestSender",
)


def _response(payload, status_code=200):
    response = mock.Mock(status_code=status_code, text=str(payload))
    response.json.return_value = payload
    return response


def _log(**overrides):
    data = {
        "sms_type": SmsType.TEST,
        "status": SmsStatus.PENDING,
        "recipient": "+8801521000000",
        "message": "hello",
        "provider": "console",
    }
    data.update(overrides)
    return SmsLog.objects.create(**data)


class SongbirdNumberTest(TestCase):
    def test_numbers_are_converted_to_the_gateway_form(self):
        self.assertEqual(to_songbird_number("+8801521000000"),
                         "8801521000000")
        self.assertEqual(to_songbird_number("01521-000000"),
                         "8801521000000")
        self.assertEqual(to_songbird_number("8801521000000"),
                         "8801521000000")


@override_settings(**SONGBIRD)
class SongbirdProviderTest(TestCase):
    def setUp(self):
        self.provider = SongbirdSmsProvider()

    def test_accepted_send_posts_a_json_body(self):
        with mock.patch(POST, return_value=_response({
            "Status": "0", "Text": "ACCEPTD", "Message_ID": "1373129",
        })) as post:
            result = self.provider.send(to="01521000000", message="hi")

        self.assertTrue(result.accepted)
        self.assertEqual(result.message_id, "1373129")
        url = post.call_args.args[0]
        body = post.call_args.kwargs["json"]
        self.assertEqual(url, "http://gateway.test:8746/sendtext")
        self.assertNotIn("test-secret-key", url)
        self.assertEqual(body["toUser"], "8801521000000")
        self.assertEqual(body["callerID"], "TestSender")
        self.assertEqual(body["messageContent"], "hi")

    def test_refused_send_is_not_retryable(self):
        with mock.patch(POST, return_value=_response({
            "Status": "109", "Text": "Invalid api key/secret key",
            "Message_ID": "",
        })):
            result = self.provider.send(to="01521000000", message="hi")
        self.assertFalse(result.accepted)
        self.assertFalse(result.retryable)
        self.assertEqual(result.status_code, "109")

    def test_tps_limit_is_retryable(self):
        with mock.patch(POST, return_value=_response({
            "Status": "137", "Text": "TPS limit exceeded",
            "Message_ID": "",
        })):
            result = self.provider.send(to="01521000000", message="hi")
        self.assertTrue(result.retryable)

    def test_connection_error_is_retryable(self):
        with mock.patch(POST, side_effect=requests.ConnectionError()):
            with self.assertRaises(SmsDeliveryError) as ctx:
                self.provider.send(to="01521000000", message="hi")
        self.assertTrue(ctx.exception.retryable)

    def test_read_timeout_is_never_retried(self):
        with mock.patch(POST, side_effect=requests.ReadTimeout()):
            with self.assertRaises(SmsDeliveryError) as ctx:
                self.provider.send(to="01521000000", message="hi")
        self.assertFalse(ctx.exception.retryable)

    def test_non_json_answer_is_an_error(self):
        response = _response(None)
        response.json.side_effect = ValueError
        with mock.patch(POST, return_value=response):
            with self.assertRaises(SmsDeliveryError) as ctx:
                self.provider.send(to="01521000000", message="hi")
        self.assertFalse(ctx.exception.retryable)

    @override_settings(SONGBIRD_SMS_API_KEY="")
    def test_missing_configuration_never_calls_the_gateway(self):
        with mock.patch(POST) as post:
            with self.assertRaises(SmsDeliveryError) as ctx:
                SongbirdSmsProvider().send(to="01521000000", message="hi")
        post.assert_not_called()
        self.assertIn("SONGBIRD_SMS_API_KEY_SETTINGS", str(ctx.exception))


class SendTaskTest(TestCase):
    def test_console_send_marks_the_log_sent(self):
        log = _log()
        send_sms_task.apply(args=[log.id])
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.SENT)
        self.assertTrue(log.provider_message_id.startswith("console-"))
        self.assertIsNotNone(log.sent_at)

    def test_a_log_is_never_sent_twice(self):
        log = _log(status=SmsStatus.SENT)
        with mock.patch("sms_api.tasks.SmsService.send") as send:
            send_sms_task.apply(args=[log.id])
        send.assert_not_called()

    @override_settings(**SONGBIRD)
    def test_refused_message_fails_with_the_gateway_answer(self):
        log = _log(provider="songbird")
        with mock.patch(POST, return_value=_response({
            "Status": "136", "Text": "Profile/Provider is blocked",
            "Message_ID": "",
        })):
            send_sms_task.apply(args=[log.id])
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.FAILED)
        self.assertEqual(log.provider_status, "136")
        self.assertIn("blocked", log.error_message)

    @override_settings(**SONGBIRD)
    def test_refused_message_error_includes_the_gateway_reason(self):
        log = _log(provider="songbird")
        with mock.patch(POST, return_value=_response({
            "Status": "-59", "Text": "REJECTD", "Message_ID": "-1",
            "StatusDescription": "IP Not Allowed",
        })):
            send_sms_task.apply(args=[log.id])
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.FAILED)
        self.assertEqual(
            log.error_message,
            "Gateway refused the message: -59 REJECTD (IP Not Allowed)",
        )

    @override_settings(**SONGBIRD)
    def test_a_blank_or_repeated_reason_is_left_out(self):
        for description in ("", "REJECTD"):
            log = _log(provider="songbird")
            with mock.patch(POST, return_value=_response({
                "Status": "-59", "Text": "REJECTD", "Message_ID": "-1",
                "StatusDescription": description,
            })):
                send_sms_task.apply(args=[log.id])
            log.refresh_from_db()
            self.assertEqual(
                log.error_message, "Gateway refused the message: -59 REJECTD",
            )

    @override_settings(**SONGBIRD)
    def test_retryable_error_goes_back_to_pending_for_a_retry(self):
        log = _log(provider="songbird")
        with mock.patch(POST, side_effect=requests.ConnectionError()), \
                mock.patch.object(
                    send_sms_task, "retry", side_effect=RuntimeError("retry")
                ) as retry:
            send_sms_task.apply(args=[log.id])
        retry.assert_called_once()
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.PENDING)


class RecoveryTest(TestCase):
    def _age(self, log):
        SmsLog.objects.filter(pk=log.pk).update(
            updated_at=timezone.now() - timedelta(hours=1)
        )

    def test_stuck_processing_log_fails_without_resending(self):
        log = _log(status=SmsStatus.PROCESSING)
        self._age(log)
        with mock.patch(DELAY) as delay:
            result = recover_stale_sms_logs()
        delay.assert_not_called()
        self.assertEqual(result["failed"], 1)
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.FAILED)

    def test_stale_pending_log_is_redispatched(self):
        log = _log()
        self._age(log)
        with mock.patch(DELAY) as delay:
            result = recover_stale_sms_logs()
        delay.assert_called_once_with(log.id)
        self.assertEqual(result["redispatched"], 1)


class SmsLogAPITest(TestCase):
    url = "/api/v1/sms-logs/"

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="sms-staff@example.com",
            email="sms-staff@example.com",
            password="TestPass123!",
            role="STAFF",
        )
        self.client.force_authenticate(user=self.staff)

    def _grant(self, *codenames):
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api", codename__in=codenames,
        ))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)

    def test_send_test_needs_its_permission(self):
        response = self.client.post(
            f"{self.url}send-test/", {"phone": "01521000000"},
            format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_send_test_queues_one_sms_after_commit(self):
        self._grant("send_test_sms")
        with mock.patch(DELAY) as delay, \
                self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"{self.url}send-test/", {"phone": "+880 1521-000000"},
                format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        log = SmsLog.objects.get()
        self.assertEqual(log.recipient, "+8801521000000")
        self.assertEqual(log.sms_type, SmsType.TEST)
        self.assertEqual(log.created_by, self.staff)
        self.assertTrue(log.message)
        delay.assert_called_once_with(log.id)

    def test_send_test_refuses_an_invalid_phone(self):
        self._grant("send_test_sms")
        response = self.client.post(
            f"{self.url}send-test/", {"phone": "call me"}, format="json")
        self.assertEqual(response.status_code,
                         status.HTTP_400_BAD_REQUEST)
        self.assertFalse(SmsLog.objects.exists())

    def test_list_needs_view_permission(self):
        _log()
        self.assertEqual(self.client.get(self.url).status_code,
                         status.HTTP_403_FORBIDDEN)
        self._grant("view_smslog")
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_check_status_stores_the_raw_report(self):
        self._grant("check_sms_delivery")
        log = _log(status=SmsStatus.SENT, provider_message_id="console-1")
        response = self.client.post(f"{self.url}{log.id}/check-status/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        log.refresh_from_db()
        self.assertEqual(log.delivery_report["messageid"], "console-1")
        self.assertIsNotNone(log.delivery_checked_at)

    def test_check_status_without_message_id_is_refused(self):
        self._grant("check_sms_delivery")
        log = _log(status=SmsStatus.FAILED)
        response = self.client.post(f"{self.url}{log.id}/check-status/")
        self.assertEqual(response.status_code,
                         status.HTTP_400_BAD_REQUEST)

    @override_settings(**SONGBIRD)
    def test_unreachable_gateway_on_check_status_returns_502(self):
        self._grant("check_sms_delivery")
        log = _log(status=SmsStatus.SENT, provider="songbird",
                   provider_message_id="1373129")
        with mock.patch(POST, side_effect=requests.ConnectionError()):
            response = self.client.post(
                f"{self.url}{log.id}/check-status/")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)


class ProviderSelectionTest(TestCase):
    def test_unknown_provider_is_a_configuration_error(self):
        from django.core.exceptions import ImproperlyConfigured
        with self.assertRaises(ImproperlyConfigured):
            get_provider("carrier-pigeon")

    def test_queue_uses_the_configured_provider(self):
        with mock.patch(DELAY):
            log = SmsService.queue(
                sms_type=SmsType.TEST,
                recipient="01521000000",
                message="hi",
            )
        self.assertEqual(log.provider, "console")
