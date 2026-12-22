# sms_api/tests.py
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

import requests
from http.client import RemoteDisconnected
from urllib3.exceptions import (
    MaxRetryError,
    NewConnectionError,
    ProtocolError,
)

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


def _connect_refused():
    """What `requests` raises when the connection is refused (not sent)."""
    return requests.ConnectionError(MaxRetryError(
        None, "/sendtext", NewConnectionError(None, "Connection refused")))


def _connection_dropped():
    """What `requests` raises when the peer hangs up mid-request."""
    return requests.ConnectionError(
        ProtocolError("Connection aborted.", RemoteDisconnected()))

SONGBIRD = dict(
    SONGBIRD_SMS_BASE_URL="http://gateway.test:8746/",
    SONGBIRD_SMS_API_KEY="test-api-key",
    SONGBIRD_SMS_SECRET_KEY="test-secret-key",
    SONGBIRD_SMS_CALLER_ID="TestSender",
    SONGBIRD_SMS_NON_MASKED_CALLER_ID="01700000000",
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

    def test_non_masked_send_uses_the_non_masked_caller_id(self):
        with mock.patch(POST, return_value=_response({
            "Status": "0", "Text": "ACCEPTD", "Message_ID": "9",
        })) as post:
            result = self.provider.send(
                to="01521000000", message="hi", sender_type="NON_MASKED")
        self.assertTrue(result.accepted)
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["callerID"], "01700000000")
        self.assertEqual(body["toUser"], "8801521000000")
        self.assertEqual(body["messageContent"], "hi")

    @override_settings(SONGBIRD_SMS_CALLER_ID="")
    def test_masked_sending_needs_the_masked_sender_id_only(self):
        provider = SongbirdSmsProvider()  # re-read the settings
        with mock.patch(POST, return_value=_response({
            "Status": "0", "Text": "ACCEPTD", "Message_ID": "9",
        })) as post:
            result = provider.send(
                to="01521000000", message="hi", sender_type="NON_MASKED")
            self.assertTrue(result.accepted)
            with self.assertRaises(SmsDeliveryError) as ctx:
                provider.send(to="01521000000", message="hi")
        self.assertIn(
            "SONGBIRD_SMS_CALLER_ID_SETTINGS", str(ctx.exception))
        self.assertEqual(post.call_count, 1)

    @override_settings(SONGBIRD_SMS_NON_MASKED_CALLER_ID="")
    def test_non_masked_sending_needs_the_non_masked_sender_only(self):
        provider = SongbirdSmsProvider()
        with mock.patch(POST, return_value=_response({
            "Status": "0", "Text": "ACCEPTD", "Message_ID": "9",
        })) as post:
            self.assertTrue(
                provider.send(to="01521000000", message="hi").accepted)
            with self.assertRaises(SmsDeliveryError) as ctx:
                provider.send(
                    to="01521000000", message="hi",
                    sender_type="NON_MASKED")
        self.assertIn(
            "SONGBIRD_SMS_NON_MASKED_CALLER_ID_SETTINGS",
            str(ctx.exception))
        self.assertEqual(post.call_count, 1)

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

    def test_refused_connection_is_retryable(self):
        with mock.patch(POST, side_effect=_connect_refused()):
            with self.assertRaises(SmsDeliveryError) as ctx:
                self.provider.send(to="01521000000", message="hi")
        self.assertTrue(ctx.exception.retryable)

    def test_connect_timeout_is_retryable(self):
        with mock.patch(POST, side_effect=requests.ConnectTimeout()):
            with self.assertRaises(SmsDeliveryError) as ctx:
                self.provider.send(to="01521000000", message="hi")
        self.assertTrue(ctx.exception.retryable)

    def test_connection_dropped_after_sending_is_never_retried(self):
        for error in (_connection_dropped(), requests.ConnectionError()):
            with mock.patch(POST, side_effect=error):
                with self.assertRaises(SmsDeliveryError) as ctx:
                    self.provider.send(to="01521000000", message="hi")
            self.assertFalse(ctx.exception.retryable)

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

    @override_settings(SONGBIRD_SMS_BASE_URL="")
    def test_a_blank_gateway_url_is_refused_not_defaulted(self):
        """The address comes only from env.py; there is no code default."""
        with mock.patch(POST) as post:
            with self.assertRaises(SmsDeliveryError) as ctx:
                SongbirdSmsProvider().send(to="01521000000", message="hi")
            with self.assertRaises(SmsDeliveryError):
                SongbirdSmsProvider().get_status("123")
        post.assert_not_called()
        self.assertIn("SONGBIRD_SMS_BASE_URL_SETTINGS", str(ctx.exception))
        self.assertFalse(ctx.exception.retryable)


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
        with mock.patch(POST, side_effect=_connect_refused()), \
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

    def _log(self, status_value):
        return SmsLog.objects.create(
            recipient="+8801521000000", message="m",
            sms_type=SmsType.TEST, status=status_value)

    def test_status_filter_takes_several_statuses(self):
        self._grant("view_smslog")
        sent = self._log(SmsStatus.SENT)
        failed = self._log(SmsStatus.FAILED)
        self._log(SmsStatus.PENDING)

        response = self.client.get(
            f"{self.url}?status={SmsStatus.SENT},{SmsStatus.FAILED}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            {row["id"] for row in response.data["results"]},
            {sent.id, failed.id})

    def test_status_filter_still_takes_one_status(self):
        self._grant("view_smslog")
        failed = self._log(SmsStatus.FAILED)
        self._log(SmsStatus.SENT)

        response = self.client.get(f"{self.url}?status={SmsStatus.FAILED}")

        self.assertEqual(
            [row["id"] for row in response.data["results"]], [failed.id])

    def test_status_filter_rejects_an_unknown_status(self):
        self._grant("view_smslog")
        self._log(SmsStatus.SENT)

        for value in ("99", "3,99", "abc"):
            response = self.client.get(f"{self.url}?status={value}")
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST, value)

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

    def test_send_test_defaults_to_masked_and_can_be_non_masked(self):
        self._grant("send_test_sms")
        with mock.patch(DELAY), \
                self.captureOnCommitCallbacks(execute=True):
            masked = self.client.post(
                f"{self.url}send-test/", {"phone": "01521000000"},
                format="json")
            plain = self.client.post(
                f"{self.url}send-test/",
                {"phone": "01521000000", "sender_type": "NON_MASKED"},
                format="json")
            bad = self.client.post(
                f"{self.url}send-test/",
                {"phone": "01521000000", "sender_type": "OTHER"},
                format="json")
        self.assertEqual(masked.data["sender_type"], "MASKED")
        self.assertEqual(plain.data["sender_type"], "NON_MASKED")
        self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)

    @override_settings(**SONGBIRD)
    def test_the_send_task_passes_the_sender_type_to_the_provider(self):
        log = _log(provider="songbird", sender_type="NON_MASKED")
        with mock.patch(POST, return_value=_response({
            "Status": "0", "Text": "ACCEPTD", "Message_ID": "5",
        })) as post:
            send_sms_task(log.id)
        self.assertEqual(
            post.call_args.kwargs["json"]["callerID"], "01700000000")
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.SENT)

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
        with mock.patch(POST, side_effect=_connect_refused()):
            response = self.client.post(
                f"{self.url}{log.id}/check-status/")
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)


class SmsSummaryTest(TestCase):
    """/sms-logs/summary/ and /sms-campaigns/summary/ (issue #764)."""

    LOGS = "/api/v1/sms-logs/summary/"
    CAMPAIGNS = "/api/v1/sms-campaigns/summary/"

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="sum@example.com", email="sum@example.com",
            password="TestPass123!", role="STAFF")
        self.client.force_authenticate(user=self.staff)

    def _grant(self, *codenames):
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api", codename__in=codenames))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)

    def _log(self, status_value, age=timedelta(0), **kwargs):
        log = SmsLog.objects.create(
            recipient="+8801521000000", message="m",
            sms_type=kwargs.pop("sms_type", SmsType.TEST),
            status=status_value, **kwargs)
        SmsLog.objects.filter(pk=log.pk).update(
            created_at=timezone.now() - age)
        return log

    def test_both_endpoints_need_their_view_permission(self):
        self.assertEqual(
            self.client.get(self.LOGS).status_code,
            status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.get(self.CAMPAIGNS).status_code,
            status.HTTP_403_FORBIDDEN)

    def test_logs_count_by_status_and_failure_rate(self):
        self._grant("view_smslog")
        for value in (SmsStatus.SENT,) * 3 + (SmsStatus.FAILED,):
            self._log(value)
        self._log(SmsStatus.PENDING)
        self._log(SmsStatus.PROCESSING)

        data = self.client.get(self.LOGS).data

        self.assertEqual(data["total"], 6)
        self.assertEqual(data["sent"], 3)
        self.assertEqual(data["failed"], 1)
        self.assertEqual(data["pending"], 1)
        self.assertEqual(data["processing"], 1)
        self.assertEqual(data["in_progress"], 2)
        self.assertEqual(data["failure_rate"], 25.0)
        self.assertEqual(data["period"], "7d")

    def test_failure_rate_is_null_until_something_finished(self):
        self._grant("view_smslog")
        self._log(SmsStatus.PENDING)
        self.assertIsNone(self.client.get(self.LOGS).data["failure_rate"])

    def test_period_limits_the_window(self):
        self._grant("view_smslog")
        self._log(SmsStatus.SENT)
        self._log(SmsStatus.SENT, age=timedelta(days=3))
        self._log(SmsStatus.SENT, age=timedelta(days=20))
        self._log(SmsStatus.SENT, age=timedelta(days=60))

        def total(period):
            return self.client.get(
                self.LOGS, {"period": period}).data["total"]

        self.assertEqual(total("7d"), 2)
        self.assertEqual(total("30d"), 3)
        self.assertEqual(total("all"), 4)
        self.assertLessEqual(total("today"), 2)
        self.assertGreaterEqual(total("today"), 1)

    @override_settings(SMS_CAMPAIGN_TIMEZONE="Asia/Dhaka")
    def test_today_starts_at_local_midnight(self):
        self._grant("view_smslog")
        self._log(SmsStatus.SENT)
        self._log(SmsStatus.SENT, age=timedelta(hours=30))
        self.assertEqual(
            self.client.get(self.LOGS, {"period": "today"}).data["total"], 1)

    def test_an_unknown_period_is_a_400(self):
        self._grant("view_smslog")
        response = self.client.get(self.LOGS, {"period": "year"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_the_status_filter_is_ignored_but_the_others_apply(self):
        from sms_api.models import SmsCampaign
        self._grant("view_smslog")
        campaign = SmsCampaign.objects.create(name="C", message="Hi")
        self._log(SmsStatus.SENT, campaign=campaign)
        self._log(SmsStatus.FAILED, campaign=campaign)
        self._log(SmsStatus.SENT)

        data = self.client.get(self.LOGS, {
            "campaign": campaign.pk, "status": SmsStatus.FAILED}).data

        self.assertEqual(data["total"], 2)
        self.assertEqual(data["sent"], 1)
        self.assertEqual(data["failed"], 1)

    def test_search_and_type_filters_apply(self):
        self._grant("view_smslog")
        self._log(SmsStatus.SENT, sms_type=SmsType.WELCOME)
        self._log(SmsStatus.SENT)

        by_type = self.client.get(
            self.LOGS, {"sms_type": SmsType.WELCOME}).data
        by_search = self.client.get(self.LOGS, {"search": "99999"}).data

        self.assertEqual(by_type["total"], 1)
        self.assertEqual(by_search["total"], 0)

    def test_campaigns_by_status_next_send_and_messages(self):
        from sms_api.models import SmsCampaign
        self._grant("view_smscampaign")
        soon = timezone.now() + timedelta(hours=2)
        later = timezone.now() + timedelta(days=2)
        SmsCampaign.objects.create(name="a", message="x", status="SENDING")
        SmsCampaign.objects.create(
            name="b", message="x", status="SCHEDULED", scheduled_at=later)
        SmsCampaign.objects.create(
            name="c", message="x", status="SCHEDULED", scheduled_at=soon)
        done = SmsCampaign.objects.create(
            name="d", message="x", status="COMPLETED")
        self._log(SmsStatus.SENT, campaign=done)
        self._log(SmsStatus.SENT, campaign=done)
        self._log(SmsStatus.FAILED, campaign=done)
        self._log(SmsStatus.SENT)  # not a campaign message

        data = self.client.get(self.CAMPAIGNS).data

        self.assertEqual(data["total"], 4)
        self.assertEqual(data["by_status"]["SENDING"], 1)
        self.assertEqual(data["by_status"]["SCHEDULED"], 2)
        self.assertEqual(data["by_status"]["COMPLETED"], 1)
        self.assertEqual(data["by_status"]["DRAFT"], 0)
        self.assertEqual(
            parse_datetime(data["next_scheduled_at"]).replace(
                microsecond=0),
            soon.replace(microsecond=0))
        self.assertEqual(data["messages"]["sent"], 2)
        self.assertEqual(data["messages"]["failed"], 1)
        self.assertEqual(data["messages"]["failure_rate"], 33.3)

    def test_campaign_summary_without_campaigns(self):
        self._grant("view_smscampaign")
        data = self.client.get(self.CAMPAIGNS).data
        self.assertEqual(data["total"], 0)
        self.assertIsNone(data["next_scheduled_at"])
        self.assertIsNone(data["messages"]["failure_rate"])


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


class PhoneVerificationTest(TestCase):
    """SMS code verification of User.phone (issue #681)."""

    REQUEST = "/api/v1/auth/phone-verification/request/"
    CONFIRM = "/api/v1/auth/phone-verification/confirm/"
    STATUS = "/api/v1/auth/phone-verification/status/"

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.user = User.objects.create_user(
            username="verify-me", email="verify-me@example.com",
            password="TestPass123!", phone="+8801711000001")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _request(self):
        resp = self.client.post(self.REQUEST)
        self.assertEqual(resp.status_code, 200, resp.data)
        log = SmsLog.objects.filter(
            sms_type=SmsType.PHONE_VERIFICATION).order_by("-id").first()
        return re.search(r"\b(\d{6})\b", log.message).group(1)

    def _age_codes(self, seconds):
        from sms_api.models import PhoneVerification
        for row in PhoneVerification.objects.all():
            PhoneVerification.objects.filter(pk=row.pk).update(
                created_at=row.created_at - timedelta(seconds=seconds))

    def test_login_is_required(self):
        anon = APIClient()
        for method, url in ((anon.post, self.REQUEST),
                            (anon.post, self.CONFIRM),
                            (anon.get, self.STATUS)):
            self.assertIn(method(url).status_code, (401, 403))

    def test_request_sends_an_sms_with_a_six_digit_code(self):
        code = self._request()
        log = SmsLog.objects.get(sms_type=SmsType.PHONE_VERIFICATION)
        self.assertEqual(log.recipient, "+8801711000001")
        self.assertEqual(log.related_user, self.user)
        self.assertEqual(len(code), 6)
        from sms_api.models import PhoneVerification
        record = PhoneVerification.objects.get()
        self.assertNotIn(code, record.code_hash)
        self.assertEqual(record.phone, "+8801711000001")

    def test_request_needs_a_phone(self):
        self.user.phone = None
        self.user.save()
        resp = self.client.post(self.REQUEST)
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(SmsLog.objects.exists())

    def test_correct_code_verifies_the_phone(self):
        self.assertFalse(self.client.get(self.STATUS).data["phone_verified"])
        code = self._request()
        resp = self.client.post(self.CONFIRM, {"code": code}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        info = self.client.get(self.STATUS).data
        self.assertTrue(info["phone_verified"])
        self.assertEqual(info["phone"], "+8801711000001")
        me = self.client.get("/api/v1/users/me/")
        self.assertTrue(me.data["phone_verified"])

    def test_already_verified_cannot_request_again(self):
        code = self._request()
        self.client.post(self.CONFIRM, {"code": code}, format="json")
        self._age_codes(600)
        self.assertEqual(self.client.post(self.REQUEST).status_code, 400)

    def test_wrong_code_is_counted_and_five_misses_lock_the_code(self):
        code = self._request()
        wrong = "000000" if code != "000000" else "111111"
        for left in (4, 3, 2, 1):
            resp = self.client.post(
                self.CONFIRM, {"code": wrong}, format="json")
            self.assertEqual(resp.status_code, 400)
            self.assertIn(f"{left} attempt(s) left", str(resp.data))
        resp = self.client.post(self.CONFIRM, {"code": wrong}, format="json")
        self.assertEqual(resp.status_code, 400)
        # Locked: even the right code is refused now.
        resp = self.client.post(self.CONFIRM, {"code": code}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(self.client.get(self.STATUS).data["phone_verified"])

    def test_code_format_is_checked(self):
        self._request()
        for bad in ("12345", "1234567", "abcdef", ""):
            resp = self.client.post(self.CONFIRM, {"code": bad}, format="json")
            self.assertEqual(resp.status_code, 400, bad)

    def test_expired_code_is_refused(self):
        from sms_api.models import PhoneVerification
        code = self._request()
        PhoneVerification.objects.update(
            expires_at=timezone.now() - timedelta(seconds=1))
        resp = self.client.post(self.CONFIRM, {"code": code}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_no_code_requested_is_refused(self):
        resp = self.client.post(self.CONFIRM, {"code": "123456"},
                                format="json")
        self.assertEqual(resp.status_code, 400)

    def test_a_second_request_within_two_minutes_is_refused(self):
        self._request()
        resp = self.client.post(self.REQUEST)
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(SmsLog.objects.count(), 1)

    def test_a_new_code_replaces_the_old_one(self):
        first = self._request()
        self._age_codes(130)
        second = self._request()
        if first == second:
            self.skipTest("the two random codes happened to match")
        resp = self.client.post(self.CONFIRM, {"code": first}, format="json")
        self.assertEqual(resp.status_code, 400)
        resp = self.client.post(self.CONFIRM, {"code": second},
                                format="json")
        self.assertEqual(resp.status_code, 200)

    def test_at_most_five_codes_an_hour(self):
        for _ in range(5):
            self._request()
            self._age_codes(130)
        resp = self.client.post(self.REQUEST)
        self.assertEqual(resp.status_code, 429)

    def test_changing_the_phone_makes_it_unverified_again(self):
        code = self._request()
        self.client.post(self.CONFIRM, {"code": code}, format="json")
        self.assertTrue(self.client.get(self.STATUS).data["phone_verified"])
        self.user.phone = "+8801722000002"
        self.user.save()
        self.assertFalse(self.client.get(self.STATUS).data["phone_verified"])
        # Changing back finds the earlier verified record again.
        self.user.phone = "+8801711000001"
        self.user.save()
        self.assertTrue(self.client.get(self.STATUS).data["phone_verified"])

    def test_admin_user_list_and_detail_show_the_badge(self):
        staff = User.objects.create_user(
            username="vstaff", email="vstaff@example.com", role="STAFF",
            password="TestPass123!", phone="+8801733000003")
        other = User.objects.create_user(
            username="vstaff2", email="vstaff2@example.com", role="STAFF",
            password="TestPass123!", phone="+8801733000004")
        from sms_api.models import PhoneVerification
        PhoneVerification.objects.create(
            user=staff, phone=staff.phone, code_hash="x",
            expires_at=timezone.now(), verified_at=timezone.now())
        owner = User.objects.create_superuser(
            username="vowner", email="vowner@example.com",
            password="TestPass123!")
        self.client.force_authenticate(user=owner)
        rows = {r["id"]: r["phone_verified"] for r in
                self.client.get("/api/v1/users/").data["results"]}
        self.assertTrue(rows[staff.id])
        self.assertFalse(rows[other.id])
        detail = self.client.get(f"/api/v1/users/{staff.id}/")
        self.assertTrue(detail.data["phone_verified"])

    def test_customer_detail_shows_the_badge(self):
        from customer_api.models import CustomerProfile
        from sms_api.models import PhoneVerification
        profile = CustomerProfile.objects.create(
            user=self.user, phone="01711000001", customer_type="WEBSITE")
        owner = User.objects.create_superuser(
            username="cowner", email="cowner@example.com",
            password="TestPass123!")
        self.client.force_authenticate(user=owner)
        url = f"/api/v1/customers/{profile.id}/"
        self.assertFalse(self.client.get(url).data["phone_verified"])
        PhoneVerification.objects.create(
            user=self.user, phone=self.user.phone, code_hash="x",
            expires_at=timezone.now(), verified_at=timezone.now())
        self.assertTrue(self.client.get(url).data["phone_verified"])

    def test_the_code_is_never_shown_in_the_sms_log(self):
        code = self._request()
        log = SmsLog.objects.get(sms_type=SmsType.PHONE_VERIFICATION)
        # Waiting to be sent: the real text is stored, the API hides it.
        self.assertIn(code, log.message)
        staff = User.objects.create_superuser(
            username="log-viewer", email="log-viewer@example.com",
            password="TestPass123!")
        viewer = APIClient()
        viewer.force_authenticate(user=staff)
        shown = viewer.get(f"/api/v1/sms-logs/{log.id}/").data["message"]
        self.assertNotIn(code, shown)
        self.assertIn("******", shown)
        # Once sent, the stored copy is redacted too.
        send_sms_task.apply(args=[log.id])
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.SENT)
        self.assertNotIn(code, log.message)
        self.assertIn("******", log.message)

    def test_a_failed_send_also_redacts_the_stored_code(self):
        code = self._request()
        log = SmsLog.objects.get(sms_type=SmsType.PHONE_VERIFICATION)
        with mock.patch(
            "sms_api.tasks.SmsService.send",
            side_effect=SmsDeliveryError("refused"),
        ):
            send_sms_task.apply(args=[log.id])
        log.refresh_from_db()
        self.assertEqual(log.status, SmsStatus.FAILED)
        self.assertNotIn(code, log.message)

    def test_recovery_redacts_a_log_that_ended_without_the_task(self):
        code = self._request()
        SmsLog.objects.filter(sms_type=SmsType.PHONE_VERIFICATION).update(
            status=SmsStatus.SENT)
        recover_stale_sms_logs()
        log = SmsLog.objects.get(sms_type=SmsType.PHONE_VERIFICATION)
        self.assertNotIn(code, log.message)


class SmsSenderLabelTest(TestCase):
    """SMS text starts with FRONTEND_BASE_URL, as the signup email links do."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="label-user", email="label-user@example.com",
            password="TestPass123!", phone="+8801711000077")

    @override_settings(
        FRONTEND_BASE_URL="https://shop.example.com/",
        PROJECT_NAME="Some Project",
    )
    def test_verification_sms_uses_the_frontend_url(self):
        from sms_api.services.phone_verification import request_code
        request_code(self.user)
        log = SmsLog.objects.filter(
            sms_type=SmsType.PHONE_VERIFICATION).latest("id")
        self.assertTrue(log.message.startswith(
            "https://shop.example.com: your verification code is "))
        self.assertNotIn("Some Project", log.message)

    @override_settings(FRONTEND_BASE_URL="", PROJECT_NAME="Some Project")
    def test_falls_back_to_the_project_name_when_the_url_is_blank(self):
        from sms_api.services import sms_sender_label
        self.assertEqual(sms_sender_label(), "Some Project")


class PhoneVerificationHistoryTest(TestCase):
    """Read-only history for staff (issue #683)."""

    URL = "/api/v1/phone-verifications/"

    def setUp(self):
        self.user = User.objects.create_user(
            username="hist-user", email="hist-user@example.com",
            password="TestPass123!", phone="+8801711000001")
        self.other = User.objects.create_user(
            username="hist-other", email="hist-other@example.com",
            password="TestPass123!", phone="+8801711000002")
        self.client = APIClient()

    def _staff(self, *codenames):
        self._staff_count = getattr(self, "_staff_count", 0) + 1
        name = f"hist-staff-{self._staff_count}"
        staff = User.objects.create_user(
            username=name, email=f"{name}@example.com",
            password="TestPass123!", role="STAFF")
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api", codename__in=codenames))
        self.client.force_authenticate(user=staff)

    def _record(self, user, **kwargs):
        from sms_api.models import PhoneVerification
        values = {
            "user": user, "phone": user.phone, "code_hash": "secret-hash",
            "expires_at": timezone.now() + timedelta(minutes=10),
        }
        values.update(kwargs)
        return PhoneVerification.objects.create(**values)

    def test_needs_the_view_permission(self):
        self._record(self.user)
        anon = APIClient().get(self.URL)
        self.assertIn(anon.status_code, (401, 403))
        self._staff("view_smslog")  # another SMS permission is not enough
        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self._staff("view_phoneverification")
        self.assertEqual(self.client.get(self.URL).status_code, 200)

    def test_it_is_read_only(self):
        record = self._record(self.user)
        self._staff("view_phoneverification", "add_phoneverification",
                    "change_phoneverification", "delete_phoneverification")
        self.assertEqual(
            self.client.post(self.URL, {}, format="json").status_code, 405)
        url = f"{self.URL}{record.id}/"
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(
            self.client.patch(url, {}, format="json").status_code, 405)
        self.assertEqual(self.client.delete(url).status_code, 405)

    def test_lists_newest_first_and_filters_by_user(self):
        first = self._record(self.user)
        second = self._record(self.user)
        theirs = self._record(self.other)
        self._staff("view_phoneverification")
        everyone = self.client.get(self.URL).data["results"]
        self.assertEqual(
            [row["id"] for row in everyone],
            [theirs.id, second.id, first.id])
        mine = self.client.get(f"{self.URL}?user={self.user.id}")
        self.assertEqual(
            [row["id"] for row in mine.data["results"]],
            [second.id, first.id])

    def test_status_and_no_secret(self):
        pending = self._record(self.user)
        verified = self._record(
            self.user, verified_at=timezone.now(), attempts=2)
        expired = self._record(
            self.user, expires_at=timezone.now() - timedelta(minutes=1))
        locked = self._record(self.user, attempts=5)
        self._staff("view_phoneverification")
        rows = {
            row["id"]: row for row in
            self.client.get(f"{self.URL}?user={self.user.id}").data["results"]
        }
        self.assertEqual(rows[pending.id]["status"], "PENDING")
        self.assertEqual(rows[verified.id]["status"], "VERIFIED")
        self.assertEqual(rows[expired.id]["status"], "EXPIRED")
        self.assertEqual(rows[locked.id]["status"], "LOCKED")
        self.assertEqual(rows[verified.id]["attempts"], 2)
        self.assertEqual(rows[pending.id]["phone"], "+8801711000001")
        for row in rows.values():
            self.assertNotIn("code_hash", row)
            self.assertNotIn("secret-hash", str(row))

    def test_customer_detail_returns_the_user_id(self):
        from customer_api.models import CustomerProfile
        profile = CustomerProfile.objects.create(
            user=self.user, phone="01711000001", customer_type="WEBSITE")
        owner = User.objects.create_superuser(
            username="hist-owner", email="hist-owner@example.com",
            password="TestPass123!")
        self.client.force_authenticate(user=owner)
        resp = self.client.get(f"/api/v1/customers/{profile.id}/")
        self.assertEqual(resp.data["user_id"], self.user.id)


class PhoneVerificationDjangoAdminTest(TestCase):
    """Django admin shows the history read-only and never the hash."""

    def setUp(self):
        from sms_api.models import PhoneVerification
        self.admin_user = User.objects.create_superuser(
            username="dj-admin", email="dj-admin@example.com",
            password="TestPass123!")
        user = User.objects.create_user(
            username="dj-user", email="dj-user@example.com",
            password="TestPass123!", phone="+8801711000009")
        self.record = PhoneVerification.objects.create(
            user=user, phone=user.phone, code_hash="secret-hash",
            expires_at=timezone.now() + timedelta(minutes=10))
        self.client.force_login(self.admin_user)

    def test_list_and_detail_hide_the_hash_and_are_read_only(self):
        base = "/admin/sms_api/phoneverification/"
        listing = self.client.get(base)
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, "+8801711000009")
        self.assertNotContains(listing, "secret-hash")
        detail = self.client.get(f"{base}{self.record.id}/change/")
        self.assertEqual(detail.status_code, 200)
        self.assertNotContains(detail, "secret-hash")
        self.assertEqual(self.client.get(f"{base}add/").status_code, 403)
        self.assertEqual(
            self.client.post(f"{base}{self.record.id}/delete/").status_code,
            403)


class WelcomeSmsTest(TestCase):
    """Welcome SMS at sign-up, like the welcome email (issue #692)."""

    URL = "/api/v1/auth/register/"

    def _payload(self, **extra):
        data = {
            "email": "welcome-sms@example.com",
            "password": "SecurePassword123!",
            "confirm_password": "SecurePassword123!",
            "first_name": "Rima",
            "phone": "+8801711000123",
        }
        data.update(extra)
        return data

    @override_settings(FRONTEND_BASE_URL="https://shop.example.com/")
    def test_signup_queues_one_welcome_sms(self):
        resp = APIClient().post(self.URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 201)
        logs = SmsLog.objects.filter(sms_type=SmsType.WELCOME)
        self.assertEqual(logs.count(), 1)
        log = logs.get()
        self.assertEqual(log.recipient, "+8801711000123")
        self.assertEqual(
            log.message,
            "Welcome to https://shop.example.com, Rima! "
            "Your account is ready.")
        self.assertEqual(log.related_user.email, "welcome-sms@example.com")

    def test_a_failed_sms_never_fails_the_signup(self):
        with mock.patch(
            "sms_api.services.welcome.SmsService.queue",
            side_effect=RuntimeError("boom"),
        ):
            resp = APIClient().post(self.URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 201)
        self.assertFalse(SmsLog.objects.filter(
            sms_type=SmsType.WELCOME).exists())

    def test_a_broker_error_on_dispatch_never_fails_the_signup(self):
        with mock.patch(DELAY, side_effect=RuntimeError("broker down")):
            with self.captureOnCommitCallbacks(execute=True):
                resp = APIClient().post(
                    self.URL, self._payload(), format="json")
        self.assertEqual(resp.status_code, 201)
        log = SmsLog.objects.get(sms_type=SmsType.WELCOME)
        self.assertEqual(log.status, SmsStatus.PENDING)
        self.assertIn("Dispatch failed", log.error_message)

    def test_an_invalid_signup_sends_nothing(self):
        resp = APIClient().post(
            self.URL, self._payload(phone="12"), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(SmsLog.objects.filter(
            sms_type=SmsType.WELCOME).exists())

    def test_no_phone_no_sms(self):
        from sms_api.services import queue_welcome_sms
        user = User.objects.create_user(
            username="no-phone", email="no-phone@example.com",
            password="TestPass123!")
        self.assertIsNone(queue_welcome_sms(user))


class SmsTemplateServiceTest(TestCase):
    """Rendering and SMS size (issue #704)."""

    def test_renders_the_placeholders(self):
        from sms_api.services import templates
        with override_settings(FRONTEND_BASE_URL="https://shop.example/"):
            text = templates.render_message(
                "Hi {first_name} ({full_name}) from {store}",
                first_name="Rina", full_name="Rina Akter")
        self.assertEqual(
            text, "Hi Rina (Rina Akter) from https://shop.example")

    def test_a_missing_name_becomes_customer(self):
        from sms_api.services import templates
        self.assertEqual(
            templates.render_message("Hello {first_name}", first_name=None),
            "Hello Customer")
        self.assertEqual(
            templates.render_message("Hello {full_name}", full_name="  "),
            "Hello Customer")

    def test_render_for_user_uses_the_account_names(self):
        from sms_api.services import templates
        user = User(first_name="Rina", last_name="Akter")
        self.assertEqual(
            templates.render_for_user("{first_name}|{full_name}", user),
            "Rina|Rina Akter")

    def test_a_value_that_looks_like_a_placeholder_is_not_expanded(self):
        from sms_api.services import templates
        self.assertEqual(
            templates.render_message("Hi {first_name}", first_name="{store}"),
            "Hi {store}")

    def test_validation(self):
        from rest_framework.exceptions import ValidationError
        from sms_api.services import templates
        self.assertEqual(
            templates.validate_template_body("Hi {first_name}!"),
            "Hi {first_name}!")
        for bad in ("", "   ", "Hi {nickname}", "Hi {first_name", "a } b",
                    "{0}", "{first_name.__class__}", "x" * 1001):
            with self.assertRaises(ValidationError, msg=bad):
                templates.validate_template_body(bad)

    def test_sms_size_gsm7_and_unicode(self):
        from sms_api.services import templates
        self.assertEqual(
            templates.describe_sms("Hello"),
            {"characters": 5, "encoding": "GSM-7", "parts": 1})
        self.assertEqual(templates.describe_sms("a" * 160)["parts"], 1)
        self.assertEqual(templates.describe_sms("a" * 161)["parts"], 2)
        self.assertEqual(templates.describe_sms("a" * 306)["parts"], 2)
        self.assertEqual(templates.describe_sms("a" * 307)["parts"], 3)
        # An extension character (here "{") counts twice.
        self.assertEqual(templates.describe_sms("{" * 81)["parts"], 2)
        self.assertEqual(templates.describe_sms("")["parts"], 0)
        uni = templates.describe_sms("a" * 69 + "—")
        self.assertEqual((uni["encoding"], uni["parts"]), ("Unicode", 1))
        self.assertEqual(
            templates.describe_sms("a" * 70 + "—")["parts"], 2)
        # Outside the BMP counts as two UTF-16 units.
        self.assertEqual(templates.describe_sms("😀" * 36)["parts"], 2)

    def test_the_example_greeting_costs_more_with_an_em_dash(self):
        from sms_api.services import templates
        text = (
            "Happy Victory Day! Today, we honor the courage and sacrifice "
            "that gave us our freedom. Wishing you and your family a proud "
            "and peaceful 16th December. Thank you for being a part of our "
            "journey! {dash} Best Computer Hub")
        em = templates.describe_sms(text.format(dash="—"))
        plain = templates.describe_sms(text.format(dash="-"))
        self.assertEqual((em["encoding"], em["parts"]), ("Unicode", 4))
        self.assertEqual((plain["encoding"], plain["parts"]), ("GSM-7", 2))


class SmsTemplateApiTest(TestCase):
    """/api/v1/sms-templates/ (issue #704)."""

    URL = "/api/v1/sms-templates/"

    def setUp(self):
        self.staff = self._user("tpl-staff", "view", "add", "change", "delete")
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def _user(self, username, *actions):
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com",
            password="TestPass123!", role="STAFF")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api",
            codename__in=[f"{a}_smstemplate" for a in actions]))
        return user

    def _create(self, name="Victory Day", body="Hi {first_name}!"):
        return self.client.post(
            self.URL, {"name": name, "body": body}, format="json")

    def test_create_records_the_author_and_reports_the_size(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["created_by"], self.staff.id)
        self.assertEqual(resp.data["size"]["parts"], 1)
        self.assertEqual(resp.data["size"]["encoding"], "GSM-7")

    def test_unknown_placeholder_and_empty_body_are_rejected(self):
        self.assertEqual(
            self._create(body="Hi {nickname}").status_code, 400)
        self.assertEqual(self._create(body="  ").status_code, 400)
        self.assertEqual(self._create(name="  ").status_code, 400)

    def test_the_name_is_unique_ignoring_case_and_spaces(self):
        self.assertEqual(self._create().status_code, 201)
        self.assertEqual(self._create(name="victory  DAY").status_code, 400)

    def test_a_deleted_template_keeps_its_name_taken(self):
        pk = self._create().data["id"]
        self.assertEqual(
            self.client.delete(f"{self.URL}{pk}/").status_code, 204)
        self.assertEqual(self._create().status_code, 400)

    def test_delete_is_a_soft_delete_and_hides_it(self):
        from sms_api.models import SmsTemplate
        pk = self._create().data["id"]
        self.client.delete(f"{self.URL}{pk}/")
        row = SmsTemplate.objects.get(pk=pk)
        self.assertFalse(row.is_active)
        self.assertIsNotNone(row.deleted_at)
        self.assertEqual(self.client.get(f"{self.URL}{pk}/").status_code, 404)
        self.assertEqual(self.client.get(self.URL).data["count"], 0)

    def test_update_changes_the_text_and_can_keep_its_own_name(self):
        pk = self._create().data["id"]
        resp = self.client.patch(
            f"{self.URL}{pk}/",
            {"name": "Victory Day", "body": "Dear {full_name}"},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["body"], "Dear {full_name}")

    def test_search(self):
        self._create(name="Eid", body="Eid Mubarak")
        self._create(name="Sale", body="Big sale")
        resp = self.client.get(self.URL + "?search=eid")
        self.assertEqual([r["name"] for r in resp.data["results"]], ["Eid"])

    def test_permissions(self):
        pk = self._create().data["id"]
        viewer = APIClient()
        viewer.force_authenticate(user=self._user("tpl-view", "view"))
        self.assertEqual(viewer.get(self.URL).status_code, 200)
        self.assertEqual(viewer.post(
            self.URL, {"name": "x", "body": "y"},
            format="json").status_code, 403)
        self.assertEqual(
            viewer.delete(f"{self.URL}{pk}/").status_code, 403)
        customer = User.objects.create_user(
            username="tpl-cust", email="tpl-cust@example.com",
            password="TestPass123!", role="CUSTOMER")
        cust = APIClient()
        cust.force_authenticate(user=customer)
        self.assertEqual(cust.get(self.URL).status_code, 403)
        self.assertIn(APIClient().get(self.URL).status_code, (401, 403))

    def test_preview_renders_and_sizes_without_saving(self):
        from sms_api.models import SmsTemplate
        resp = self.client.post(
            self.URL + "preview/",
            {"body": "Hi {first_name} — bye", "first_name": "Rina"},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["message"], "Hi Rina — bye")
        self.assertEqual(resp.data["encoding"], "Unicode")
        self.assertEqual(SmsTemplate.objects.count(), 0)

    def test_preview_falls_back_and_rejects_bad_placeholders(self):
        ok = self.client.post(
            self.URL + "preview/", {"body": "Hi {full_name}"}, format="json")
        self.assertEqual(ok.data["message"], "Hi Customer")
        bad = self.client.post(
            self.URL + "preview/", {"body": "Hi {x}"}, format="json")
        self.assertEqual(bad.status_code, 400)


CAMPAIGN_DELAY = "sms_api.tasks.dispatch_sms_campaigns_task.delay"


def make_customer(n, phone="", profile_phone=None, active=True,
                  opt_out=False, first_name="Cust"):
    """A customer account (+ profile) for campaign tests."""
    from customer_api.models import CustomerProfile
    user = User.objects.create_user(
        username=f"camp{n}", email=f"camp{n}@example.com",
        password="TestPass123!", role="CUSTOMER", first_name=first_name,
        last_name=str(n), phone=phone or None, is_active=active)
    return CustomerProfile.objects.create(
        user=user, customer_type="WEBSITE", phone=profile_phone,
        is_active=active, sms_marketing_opt_out=opt_out)


@override_settings(SMS_CAMPAIGN_BATCH_SIZE=2, SMS_CAMPAIGN_BATCH_INTERVAL=60)
class SmsCampaignServiceTest(TestCase):
    """Audience, batch sending, schedule and cancel (issue #706)."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username="camp-staff", email="camp-staff@example.com",
            password="TestPass123!", role="STAFF", first_name="Sam")
        patcher = mock.patch(DELAY)
        self.delay = patcher.start()
        self.addCleanup(patcher.stop)
        kick = mock.patch(CAMPAIGN_DELAY)
        kick.start()
        self.addCleanup(kick.stop)

    def campaign(self, message="Hi {first_name}!", **kwargs):
        from sms_api.models import SmsCampaign
        return SmsCampaign.objects.create(
            name="Greeting", message=message, created_by=self.staff,
            **kwargs)

    def audience(self, campaign):
        from collections import Counter
        from sms_api.services import campaign as svc
        skipped = Counter()
        rows = [
            (e.user.pk if e.user else None, e.phone)
            for e in svc.iter_audience(campaign, skipped)]
        return rows, dict(skipped)

    def test_audience_rules(self):
        a = make_customer(1, "+8801711000001")
        make_customer(2, "")                          # no phone
        make_customer(3, "+8801711000003", active=False)
        make_customer(4, "+8801711000004", opt_out=True)
        make_customer(5, "", profile_phone="abc")     # invalid phone
        rows, skipped = self.audience(self.campaign())
        self.assertEqual(rows, [(a.user_id, "+8801711000001")])
        # Inactive accounts are not part of "all customers".
        self.assertEqual(skipped, {
            "NO_PHONE": 1, "OPTED_OUT": 1, "INVALID_PHONE": 1})

    def test_the_same_number_in_two_forms_gets_one_sms(self):
        first = make_customer(1, "", profile_phone="01711000009")
        make_customer(2, "+8801711000009")
        rows, skipped = self.audience(self.campaign())
        self.assertEqual(rows, [(first.user_id, "+8801711000009")])
        self.assertEqual(skipped, {"DUPLICATE": 1})

    def test_an_opt_out_on_one_account_blocks_the_number_on_others(self):
        make_customer(1, "", profile_phone="017-1100 0009", opt_out=True)
        make_customer(2, "+8801711000009")
        make_customer(3, "8801711000009")
        rows, skipped = self.audience(self.campaign())
        self.assertEqual(rows, [])
        self.assertEqual(skipped, {"OPTED_OUT": 3})

    def test_selected_audience_accounts_for_everyone_chosen(self):
        from sms_api.constants import AudienceType
        chosen = make_customer(1, "+8801711000001")
        gone = make_customer(2, "+8801711000002", active=False)
        make_customer(3, "+8801711000003")
        campaign = self.campaign(audience_type=AudienceType.SELECTED)
        campaign.customers.set([chosen, gone])
        rows, skipped = self.audience(campaign)
        self.assertEqual(rows, [(chosen.user_id, "+8801711000001")])
        self.assertEqual(skipped, {"INACTIVE": 1})

    def test_preview_counts_parts_and_warns(self):
        from sms_api.services import campaign as svc
        make_customer(1, "+8801711000001")
        make_customer(2, "+8801711000002")
        campaign = self.campaign(message="Hi {first_name} — {store}")
        result = svc.preview_campaign(campaign)
        self.assertEqual(result["recipients"], 2)
        self.assertEqual(result["total_parts"], 2)
        self.assertEqual(len(result["samples"]), 2)
        self.assertTrue(any("Unicode" in w for w in result["warnings"]))

    def test_quiet_hours_warning_uses_the_campaign_timezone(self):
        from sms_api.services import campaign as svc
        # 20:00 UTC is 02:00 in Dhaka; 05:00 UTC is 11:00.
        late = timezone.now().replace(hour=20, minute=0)
        noon = timezone.now().replace(hour=5, minute=0)
        self.assertTrue(any(
            "outside" in w for w in svc.campaign_warnings("Hi", late)))
        self.assertEqual(svc.campaign_warnings("Hi", noon), [])
        with override_settings(SMS_CAMPAIGN_TIMEZONE="UTC"):
            self.assertEqual(svc.campaign_warnings("Hi", late), [])

    def test_start_snapshots_the_audience_but_creates_no_message(self):
        from sms_api.constants import CampaignStatus
        from sms_api.models import SmsCampaignRecipient
        from sms_api.services import campaign as svc
        for n in range(1, 4):
            make_customer(n, f"+880171100000{n}")
        campaign = self.campaign()
        started, _ = svc.start_campaign(campaign.pk, self.staff)
        self.assertEqual(started.status, CampaignStatus.SENDING)
        self.assertEqual(started.total_recipients, 3)
        self.assertEqual(
            SmsCampaignRecipient.objects.filter(campaign=campaign).count(),
            3)
        self.assertEqual(SmsLog.objects.count(), 0)
        self.delay.assert_not_called()

    def test_sending_goes_batch_by_batch_and_never_twice(self):
        from sms_api.constants import CampaignStatus
        from sms_api.services import campaign as svc
        for n in range(1, 6):
            make_customer(n, f"+880171100000{n}")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)

        def tick(when):
            with self.captureOnCommitCallbacks(execute=True):
                return svc.run_campaign_dispatch(now=when)

        self.assertEqual(tick(t0)["dispatched"], 2)
        self.assertEqual(self.delay.call_count, 2)
        # Still inside the gap: nothing more is sent.
        self.assertEqual(tick(t0 + timedelta(seconds=30))["dispatched"], 0)
        self.assertEqual(tick(t0 + timedelta(seconds=61))["dispatched"], 2)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SENDING)
        self.assertEqual(tick(t0 + timedelta(seconds=125))["dispatched"], 1)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.COMPLETED)
        self.assertIsNotNone(campaign.finished_at)
        self.assertEqual(tick(t0 + timedelta(seconds=999))["dispatched"], 0)
        phones = list(SmsLog.objects.values_list("recipient", flat=True))
        self.assertEqual(len(phones), 5)
        self.assertEqual(len(set(phones)), 5)
        self.assertEqual(self.delay.call_count, 5)
        log = SmsLog.objects.get(recipient="+8801711000001")
        self.assertEqual(log.sms_type, SmsType.CAMPAIGN)
        self.assertEqual(log.campaign_id, campaign.pk)
        self.assertEqual(log.message, "Hi Cust!")

    def test_a_restart_resumes_where_it_stopped(self):
        from sms_api.services import campaign as svc
        for n in range(1, 4):
            make_customer(n, f"+880171100000{n}")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        # "Restart": nothing in memory, only the database remains.
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0 + timedelta(seconds=61))
        self.assertEqual(SmsLog.objects.count(), 3)
        self.assertEqual(
            len(set(SmsLog.objects.values_list("recipient", flat=True))), 3)

    def test_an_opt_out_after_the_start_is_honoured_at_send_time(self):
        from sms_api.constants import RecipientStatus
        from sms_api.models import SmsCampaignRecipient
        from sms_api.services import campaign as svc
        kept = make_customer(1, "+8801711000001")
        late = make_customer(2, "+8801711000002")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        late.sms_marketing_opt_out = True
        late.save()
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        self.assertEqual(
            list(SmsLog.objects.values_list("recipient", flat=True)),
            ["+8801711000001"])
        skipped = SmsCampaignRecipient.objects.get(user=late.user)
        self.assertEqual(skipped.status, RecipientStatus.SKIPPED)
        self.assertEqual(skipped.skip_reason, "OPTED_OUT")
        self.assertEqual(kept.user.sms_campaign_recipients.get().status,
                         RecipientStatus.DISPATCHED)

    def test_cancel_stops_the_rest_and_fails_unsent_messages(self):
        from sms_api.constants import CampaignStatus, RecipientStatus
        from sms_api.services import campaign as svc
        for n in range(1, 6):
            make_customer(n, f"+880171100000{n}")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        svc.cancel_campaign(campaign.pk, self.staff)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.CANCELLED)
        # The two messages not yet picked up by the send task never go,
        # and they count as cancelled (never attempted), not failed.
        self.assertEqual(
            SmsLog.objects.filter(status=SmsStatus.FAILED).count(), 2)
        self.assertEqual(campaign.recipients.filter(
            status=RecipientStatus.CANCELLED).count(), 5)
        self.assertEqual(campaign.recipients.filter(
            status=RecipientStatus.DISPATCHED).count(), 0)
        with self.captureOnCommitCallbacks(execute=True):
            result = svc.run_campaign_dispatch(
                now=t0 + timedelta(seconds=500))
        self.assertEqual(result["dispatched"], 0)
        self.assertEqual(SmsLog.objects.count(), 2)

    def test_a_completed_campaign_can_be_cancelled_while_messages_are_pending(
            self):
        from sms_api.constants import CampaignStatus, RecipientStatus
        from sms_api.services import campaign as svc
        for n in range(1, 3):
            make_customer(n, f"+880171100000{n}")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        campaign.refresh_from_db()
        # One batch covered everyone, so the campaign is already done
        # although the messages have not been picked up yet.
        self.assertEqual(campaign.status, CampaignStatus.COMPLETED)
        self.assertEqual(
            SmsLog.objects.filter(status=SmsStatus.PENDING).count(), 2)

        svc.cancel_campaign(campaign.pk, self.staff)

        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.CANCELLED)
        self.assertEqual(
            SmsLog.objects.filter(status=SmsStatus.FAILED).count(), 2)
        self.assertEqual(campaign.recipients.filter(
            status=RecipientStatus.CANCELLED).count(), 2)

    def test_a_completed_campaign_with_nothing_pending_cannot_be_cancelled(
            self):
        from rest_framework.exceptions import ValidationError
        from sms_api.constants import CampaignStatus
        from sms_api.services import campaign as svc
        make_customer(1, "+8801711000001")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        SmsLog.objects.update(status=SmsStatus.SENT)
        with self.assertRaises(ValidationError):
            svc.cancel_campaign(campaign.pk, self.staff)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.COMPLETED)

    def test_start_rules(self):
        from rest_framework.exceptions import ValidationError
        from sms_api.services import campaign as svc
        empty = self.campaign()
        with self.assertRaises(ValidationError):
            svc.start_campaign(empty.pk, self.staff)   # nobody to send to
        make_customer(1, "+8801711000001")
        campaign = self.campaign()
        svc.start_campaign(campaign.pk, self.staff)
        with self.assertRaises(ValidationError):
            svc.start_campaign(campaign.pk, self.staff)  # double click
        with self.assertRaises(ValidationError):
            svc.cancel_campaign(
                svc.cancel_campaign(campaign.pk, self.staff).pk,
                self.staff)                              # already cancelled

    def test_a_scheduled_campaign_can_be_rescheduled_or_sent_now(self):
        from rest_framework.exceptions import ValidationError
        from sms_api.constants import CampaignStatus
        from sms_api.services import campaign as svc
        make_customer(1, "+8801711000001")
        t0 = timezone.now()
        campaign = self.campaign()
        svc.start_campaign(
            campaign.pk, self.staff, scheduled_at=t0 + timedelta(hours=1),
            now=t0)
        later = t0 + timedelta(hours=3)
        again, _ = svc.start_campaign(
            campaign.pk, self.staff, scheduled_at=later, now=t0)
        self.assertEqual(again.status, CampaignStatus.SCHEDULED)
        self.assertEqual(again.scheduled_at, later)
        self.assertEqual(SmsLog.objects.count(), 0)
        sent, _ = svc.start_campaign(campaign.pk, self.staff, now=t0)
        self.assertEqual(sent.status, CampaignStatus.SENDING)
        self.assertIsNone(sent.scheduled_at)
        with self.assertRaises(ValidationError):   # started: locked
            svc.start_campaign(
                campaign.pk, self.staff, scheduled_at=later, now=t0)

    def test_scheduled_campaign_starts_when_due_with_a_fresh_audience(self):
        from sms_api.constants import CampaignStatus
        from sms_api.services import campaign as svc
        from rest_framework.exceptions import ValidationError
        make_customer(1, "+8801711000001")
        campaign = self.campaign()
        t0 = timezone.now()
        with self.assertRaises(ValidationError):
            svc.start_campaign(
                campaign.pk, self.staff,
                scheduled_at=t0 + timedelta(seconds=10), now=t0)
        due = t0 + timedelta(hours=2)
        svc.start_campaign(
            campaign.pk, self.staff, scheduled_at=due, now=t0)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SCHEDULED)
        self.assertEqual(campaign.total_recipients, 0)
        make_customer(2, "+8801711000002")     # joins before the start
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0 + timedelta(hours=1))
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.SCHEDULED)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=due)
        campaign.refresh_from_db()
        self.assertEqual(campaign.total_recipients, 2)
        self.assertEqual(SmsLog.objects.count(), 2)

    def test_a_scheduled_campaign_with_nobody_completes_empty(self):
        from sms_api.constants import CampaignStatus
        from sms_api.services import campaign as svc
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(
            campaign.pk, self.staff,
            scheduled_at=t0 + timedelta(hours=1), now=t0)
        svc.run_campaign_dispatch(now=t0 + timedelta(hours=2))
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.COMPLETED)
        self.assertEqual(campaign.total_recipients, 0)

    def test_test_send_queues_one_message_for_the_sender(self):
        from sms_api.services import campaign as svc
        campaign = self.campaign(message="Hi {first_name} from {store}")
        with self.captureOnCommitCallbacks(execute=True):
            log = svc.send_test(campaign, "+8801521205142", self.staff)
        self.assertEqual(log.campaign_id, campaign.pk)
        self.assertEqual(log.recipient, "+8801521205142")
        self.assertTrue(log.message.startswith("Hi Sam from "))
        self.assertEqual(log.metadata["test"], True)
        self.delay.assert_called_once_with(log.pk)

    def test_sender_type_defaults_to_masked_and_reaches_every_message(self):
        from sms_api.services import campaign as svc
        for n in range(1, 4):
            make_customer(n, f"+880171100000{n}")
        default = self.campaign()
        self.assertEqual(default.sender_type, "MASKED")
        plain = self.campaign(sender_type="NON_MASKED")
        svc.start_campaign(plain.pk, self.staff)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=timezone.now())
        kinds = set(SmsLog.objects.filter(campaign=plain)
                    .values_list("sender_type", flat=True))
        self.assertEqual(kinds, {"NON_MASKED"})
        self.assertTrue(SmsLog.objects.filter(campaign=plain).exists())

    def test_test_send_follows_the_campaign_sender_type(self):
        from sms_api.services import campaign as svc
        campaign = self.campaign(sender_type="NON_MASKED")
        with self.captureOnCommitCallbacks(execute=True):
            log = svc.send_test(campaign, "+8801521205142", self.staff)
        self.assertEqual(log.sender_type, "NON_MASKED")

    def test_the_recovery_job_leaves_waiting_campaigns_alone(self):
        from sms_api.services import campaign as svc
        for n in range(1, 4):
            make_customer(n, f"+880171100000{n}")
        campaign = self.campaign()
        svc.start_campaign(campaign.pk, self.staff)
        old = timezone.now() + timedelta(hours=5)
        with mock.patch("django.utils.timezone.now", return_value=old):
            result = recover_stale_sms_logs()
        self.assertEqual(result, {"redispatched": 0, "failed": 0})
        self.delay.assert_not_called()


@override_settings(SMS_CAMPAIGN_BATCH_SIZE=2, SMS_CAMPAIGN_BATCH_INTERVAL=60)
class SmsCampaignApiTest(TestCase):
    """/api/v1/sms-campaigns/ (issue #706)."""

    URL = "/api/v1/sms-campaigns/"

    def setUp(self):
        for target in (DELAY, CAMPAIGN_DELAY):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.staff = self._user(
            "camp-api", ["view", "add", "change"], send=True)
        self.staff.user_permissions.add(
            Permission.objects.get(codename="view_smslog"))
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def _user(self, username, actions, send=False):
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com",
            password="TestPass123!", role="STAFF", first_name="Sam")
        codes = [f"{a}_smscampaign" for a in actions]
        if send:
            codes.append("send_sms_campaign")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api", codename__in=codes))
        return user

    def _create(self, **extra):
        payload = {"name": "Victory Day", "message": "Hi {first_name}!"}
        payload.update(extra)
        return self.client.post(self.URL, payload, format="json")

    def test_create_from_a_template_copies_its_text(self):
        from sms_api.models import SmsTemplate
        template = SmsTemplate.objects.create(
            name="Eid", body="Eid Mubarak {first_name}")
        resp = self.client.post(
            self.URL, {"name": "Eid 2026", "template": template.pk},
            format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["message"], "Eid Mubarak {first_name}")
        self.assertEqual(resp.data["status"], "DRAFT")
        template.body = "changed"
        template.save()
        pk = resp.data["id"]
        self.assertEqual(
            self.client.get(f"{self.URL}{pk}/").data["message"],
            "Eid Mubarak {first_name}")
        self.assertEqual(resp.data["created_by"], self.staff.id)

    def test_the_list_is_newest_first_unless_asked_otherwise(self):
        ids = [self._create(name=f"Campaign {n}").data["id"]
               for n in range(3)]
        listed = [row["id"] for row in
                  self.client.get(self.URL).data["results"]]
        self.assertEqual(listed, ids[::-1])
        asc = [row["id"] for row in self.client.get(
            self.URL, {"ordering": "created_at"}).data["results"]]
        self.assertEqual(asc, ids)

    def test_sender_type_default_choice_and_draft_only_edit(self):
        from sms_api.models import SmsCampaign
        self.assertEqual(self._create().data["sender_type"], "MASKED")
        self.assertEqual(
            self._create(sender_type="OTHER").status_code, 400)
        pk = self._create(sender_type="NON_MASKED").data["id"]
        self.assertEqual(
            self.client.get(f"{self.URL}{pk}/").data["sender_type"],
            "NON_MASKED")
        edit = self.client.patch(
            f"{self.URL}{pk}/", {"sender_type": "MASKED"}, format="json")
        self.assertEqual(edit.data["sender_type"], "MASKED")
        SmsCampaign.objects.filter(pk=pk).update(status="SENDING")
        locked = self.client.patch(
            f"{self.URL}{pk}/", {"sender_type": "NON_MASKED"},
            format="json")
        self.assertEqual(locked.status_code, 400)
        self.assertEqual(
            SmsCampaign.objects.get(pk=pk).sender_type, "MASKED")

    def test_a_scheduled_campaign_can_be_edited_until_it_starts(self):
        from sms_api.models import SmsCampaign
        make_customer(1, "+8801711000001")
        pk = self._create().data["id"]
        when = (timezone.now() + timedelta(hours=2)).isoformat()
        sent = self.client.post(
            f"{self.URL}{pk}/send/", {"scheduled_at": when}, format="json")
        self.assertEqual(sent.data["status"], "SCHEDULED")
        edit = self.client.patch(
            f"{self.URL}{pk}/",
            {"message": "New text", "sender_type": "NON_MASKED"},
            format="json")
        self.assertEqual(edit.status_code, 200, edit.data)
        self.assertEqual(edit.data["status"], "SCHEDULED")
        self.assertEqual(edit.data["message"], "New text")
        self.assertEqual(edit.data["sender_type"], "NON_MASKED")
        self.assertIsNotNone(edit.data["scheduled_at"])
        # A new time through the send action.
        later = (timezone.now() + timedelta(hours=5)).isoformat()
        moved = self.client.post(
            f"{self.URL}{pk}/send/", {"scheduled_at": later},
            format="json")
        self.assertEqual(moved.status_code, 200, moved.data)
        self.assertEqual(moved.data["status"], "SCHEDULED")
        # Once it has started it is locked again.
        SmsCampaign.objects.filter(pk=pk).update(status="SENDING")
        for status_value in ("SENDING", "COMPLETED", "CANCELLED"):
            SmsCampaign.objects.filter(pk=pk).update(status=status_value)
            locked = self.client.patch(
                f"{self.URL}{pk}/", {"message": "Late"}, format="json")
            self.assertEqual(locked.status_code, 400)
            resend = self.client.post(
                f"{self.URL}{pk}/send/", {"scheduled_at": later},
                format="json")
            self.assertEqual(resend.status_code, 400)

    def test_validation(self):
        self.assertEqual(
            self.client.post(
                self.URL, {"name": "x"}, format="json").status_code, 400)
        self.assertEqual(self._create(message="Hi {nick}").status_code, 400)
        self.assertEqual(
            self._create(audience_type="SELECTED").status_code, 400)
        self.assertEqual(
            self._create(audience_type="SELECTED", customers=[999]
                         ).status_code, 400)

    def test_selected_audience_and_switching_back_to_all(self):
        chosen = make_customer(1, "+8801711000001")
        resp = self._create(audience_type="SELECTED", customers=[chosen.pk])
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["customers"], [chosen.pk])
        back = self.client.patch(
            f"{self.URL}{resp.data['id']}/",
            {"audience_type": "ALL"}, format="json")
        self.assertEqual(back.data["customers"], [])

    def test_only_a_draft_can_be_edited_and_nothing_can_be_deleted(self):
        make_customer(1, "+8801711000001")
        pk = self._create().data["id"]
        self.assertEqual(self.client.patch(
            f"{self.URL}{pk}/", {"name": "Renamed"},
            format="json").status_code, 200)
        self.client.post(f"{self.URL}{pk}/send/", {}, format="json")
        self.assertEqual(self.client.patch(
            f"{self.URL}{pk}/", {"name": "Again"},
            format="json").status_code, 400)
        # There is no delete route (403 without the permission, else 405).
        self.assertIn(
            self.client.delete(f"{self.URL}{pk}/").status_code, (403, 405))

    def test_preview_send_progress_and_cancel(self):
        from sms_api.services import campaign as svc
        for n in range(1, 4):
            make_customer(n, f"+880171100000{n}")
        make_customer(9, "", opt_out=False)
        pk = self._create().data["id"]
        preview = self.client.get(f"{self.URL}{pk}/preview/")
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data["recipients"], 3)
        self.assertEqual(preview.data["skipped"], {"NO_PHONE": 1})
        sent = self.client.post(f"{self.URL}{pk}/send/", {}, format="json")
        self.assertEqual(sent.status_code, 200, sent.data)
        self.assertEqual(sent.data["status"], "SENDING")
        self.assertEqual(sent.data["total_recipients"], 3)
        self.assertEqual(sent.data["progress"]["pending"], 3)
        self.assertIn("warnings", sent.data)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch()
        detail = self.client.get(f"{self.URL}{pk}/").data
        self.assertEqual(detail["progress"]["pending"], 1)
        self.assertEqual(detail["progress"]["in_progress"], 2)
        self.assertEqual(
            self.client.get(f"{self.URL}{pk}/preview/").status_code, 400)
        cancelled = self.client.post(f"{self.URL}{pk}/cancel/")
        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        self.assertEqual(cancelled.data["status"], "CANCELLED")
        # The one never dispatched plus the two not yet picked up.
        self.assertEqual(cancelled.data["progress"]["cancelled"], 3)
        self.assertEqual(cancelled.data["progress"]["failed"], 0)
        self.assertEqual(
            self.client.post(f"{self.URL}{pk}/cancel/").status_code, 400)
        logs = self.client.get(
            f"/api/v1/sms-logs/?campaign={pk}").data["results"]
        self.assertEqual(len(logs), 2)

    def test_an_edit_that_raced_with_a_send_cannot_revert_it(self):
        from sms_api.constants import CampaignStatus
        from sms_api.models import SmsCampaign
        from sms_api.services import campaign as svc
        make_customer(1, "+8801711000001")
        pk = self._create().data["id"]
        view_cls = __import__(
            "sms_api.views.v1.sms_campaign", fromlist=["x"]
        ).SmsCampaignViewSet
        real = view_cls.get_object

        def get_then_start(view):
            obj = real(view)          # the PATCH has read a DRAFT ...
            svc.start_campaign(pk, self.staff)   # ... then a send wins
            return obj

        with mock.patch.object(view_cls, "get_object", get_then_start):
            resp = self.client.patch(
                f"{self.URL}{pk}/", {"name": "Late edit"}, format="json")
        self.assertEqual(resp.status_code, 400)
        campaign = SmsCampaign.objects.get(pk=pk)
        self.assertEqual(campaign.status, CampaignStatus.SENDING)
        self.assertEqual(campaign.total_recipients, 1)
        self.assertEqual(campaign.name, "Victory Day")

    def test_schedule_reads_a_naive_time_in_the_campaign_timezone(self):
        make_customer(1, "+8801711000001")
        pk = self._create().data["id"]
        when = (timezone.now() + timedelta(days=2)).strftime(
            "%Y-%m-%dT10:00:00")
        resp = self.client.post(
            f"{self.URL}{pk}/send/", {"scheduled_at": when}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["status"], "SCHEDULED")
        self.assertEqual(resp.data["total_recipients"], 0)
        # 10:00 in Dhaka (UTC+6) is 04:00 UTC.
        from sms_api.models import SmsCampaign
        self.assertEqual(
            SmsCampaign.objects.get(pk=pk).scheduled_at.hour, 4)
        soon = self.client.post(
            f"{self.URL}{self._create().data['id']}/send/",
            {"scheduled_at": (timezone.now() + timedelta(seconds=5))
             .isoformat()}, format="json")
        self.assertEqual(soon.status_code, 400)

    def test_test_send(self):
        pk = self._create().data["id"]
        resp = self.client.post(
            f"{self.URL}{pk}/test-send/", {"phone": "+8801521205142"},
            format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["recipient"], "+8801521205142")
        self.assertEqual(resp.data["campaign"], pk)
        self.assertEqual(self.client.post(
            f"{self.URL}{pk}/test-send/", {"phone": "nope"},
            format="json").status_code, 400)

    def test_permissions(self):
        pk = self._create().data["id"]
        no_send = APIClient()
        no_send.force_authenticate(user=self._user(
            "camp-nosend", ["view", "add", "change"]))
        for path in ("send/", "cancel/", "test-send/"):
            resp = no_send.post(
                f"{self.URL}{pk}/{path}", {"phone": "+8801521205142"},
                format="json")
            self.assertEqual(resp.status_code, 403, path)
        sender_only = APIClient()
        sender_only.force_authenticate(user=self._user(
            "camp-sendonly", [], send=True))
        self.assertEqual(sender_only.get(self.URL).status_code, 403)
        viewer = APIClient()
        viewer.force_authenticate(user=self._user("camp-view", ["view"]))
        self.assertEqual(viewer.get(self.URL).status_code, 200)
        self.assertEqual(viewer.post(
            self.URL, {"name": "x", "message": "y"},
            format="json").status_code, 403)
        customer = User.objects.create_user(
            username="camp-cust", email="camp-cust@example.com",
            password="TestPass123!", role="CUSTOMER")
        cust = APIClient()
        cust.force_authenticate(user=customer)
        self.assertEqual(cust.get(self.URL).status_code, 403)
        self.assertIn(APIClient().get(self.URL).status_code, (401, 403))


def make_contact_list(name, rows, user=None, active=True):
    """A contact list with `(phone, name)` rows, saved directly."""
    from sms_api.models import SmsContact, SmsContactList
    contact_list = SmsContactList.objects.create(
        name=name, source="test", consent_confirmed=True,
        created_by=user, is_active=active)
    SmsContact.objects.bulk_create([
        SmsContact(contact_list=contact_list, phone=p, name=n)
        for p, n in rows])
    return contact_list


class SmsContactParseTest(TestCase):
    """The import parser, shared by preview and import (issue #708)."""

    def parse(self, text):
        from sms_api.services import contacts
        return contacts.parse_contacts(text)

    def test_without_a_header_first_column_is_phone_second_is_name(self):
        out = self.parse("01711000001,Rina Akter\n+8801711000002\n")
        self.assertEqual(out["rows"], [
            ("+8801711000001", "Rina Akter"), ("+8801711000002", "")])
        self.assertEqual(out["total_rows"], 2)

    def test_with_a_header_in_any_order_and_delimiter(self):
        out = self.parse("Name;Mobile\nRina;01711000001\nSam;01711000002\n")
        self.assertEqual(out["rows"], [
            ("+8801711000001", "Rina"), ("+8801711000002", "Sam")])
        tabbed = self.parse("phone\tname\n8801711000003\tLia\n")
        self.assertEqual(tabbed["rows"], [("+8801711000003", "Lia")])

    def test_a_phone_only_header_is_fine(self):
        out = self.parse("phone\n01711000001\n")
        self.assertEqual(out["rows"], [("+8801711000001", "")])

    def test_one_form_of_a_number_is_counted_once(self):
        out = self.parse(
            "01711000001,A\n8801711000001,B\n+88 017-1100 0001,C\n")
        self.assertEqual(out["rows"], [("+8801711000001", "A")])
        self.assertEqual(out["duplicates"], 2)

    def test_invalid_rows_are_reported_with_row_numbers_and_a_hint(self):
        out = self.parse(
            "phone,name\n01711000001,A\nabc,B\n1711000002,C\n\n")
        self.assertEqual([r["row"] for r in out["invalid"]], [3, 4])
        self.assertEqual(out["invalid_total"], 2)
        self.assertEqual(len(out["rows"]), 1)
        # A leading 0 dropped by a spreadsheet is called out.
        self.assertIn("leading 0", out["invalid"][1]["reason"])

    def test_a_bom_blank_lines_and_name_cleanup(self):
        out = self.parse("﻿01711000001,  Rina   Akter  \n\n,\n")
        self.assertEqual(out["rows"], [("+8801711000001", "Rina Akter")])
        self.assertEqual(out["total_rows"], 1)

    def test_errors(self):
        from rest_framework.exceptions import ValidationError
        from sms_api.services import contacts
        for bad in ("", "   \n  ", "id,name\n1,x\n"):
            with self.assertRaises(ValidationError, msg=repr(bad)):
                self.parse(bad)
        with self.assertRaises(ValidationError):
            contacts.decode_upload("é".encode("latin-1"))
        with self.assertRaises(ValidationError):
            contacts.decode_upload(b"0" * (contacts.MAX_IMPORT_BYTES + 1))
        self.assertEqual(
            contacts.decode_upload("﻿abc".encode("utf-8")), "abc")

    def test_an_xlsx_workbook_is_read_like_a_csv(self):
        from sms_api.services import contacts
        data = _xlsx_bytes([
            ["phone", "name"],
            [1711000001, "Rina, Akter"],        # number cell, comma in name
            ["01711000002", "Sam"],             # text cell keeps its 0
            [1711000003.0, None],               # float cell, no name
            [None, None],                       # blank row is skipped
        ])
        out = self.parse(contacts.decode_upload(data))
        self.assertEqual(out["rows"], [("+8801711000002", "Sam")])
        self.assertEqual(out["total_rows"], 3)
        fixed = contacts.parse_contacts(
            contacts.decode_upload(data), add_leading_zero=True)
        self.assertEqual(fixed["rows"], [
            ("+8801711000001", "Rina, Akter"),
            ("+8801711000002", "Sam"),
            ("+8801711000003", ""),
        ])
        self.assertEqual(fixed["leading_zero_added"], 2)

    def test_old_xls_and_broken_workbooks_are_refused(self):
        from rest_framework.exceptions import ValidationError
        from sms_api.services import contacts
        with self.assertRaises(ValidationError):
            contacts.decode_upload(b"\xd0\xcf\x11\xe0" + b"0" * 20)
        with self.assertRaises(ValidationError):
            contacts.decode_upload(b"PK\x03\x04 not a workbook")


def _xlsx_bytes(rows):
    import io
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


class SmsContactApiTest(TestCase):
    """/api/v1/sms-contact-lists/ and /sms-do-not-message/ (issue #708)."""

    URL = "/api/v1/sms-contact-lists/"
    DNM = "/api/v1/sms-do-not-message/"
    CSV = "phone,name\n01711000001,Rina\n01711000002,Sam\nbad,X\n"

    def setUp(self):
        self.staff = self._user(
            "ctc-staff", ["view", "add", "change", "delete"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def _user(self, username, actions, model="smscontactlist"):
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com",
            password="TestPass123!", role="STAFF")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api",
            codename__in=[f"{a}_{model}" for a in actions]))
        return user

    def _create(self, **extra):
        payload = {"name": "Event", "source": "sheet", "text": self.CSV,
                   "consent_confirmed": True}
        payload.update(extra)
        return self.client.post(self.URL, payload, format="json")

    def test_preview_reports_without_saving(self):
        from sms_api.models import SmsContactList, SmsDoNotMessage
        SmsDoNotMessage.objects.create(phone="+8801711000002")
        make_customer(1, "+8801711000001")
        resp = self.client.post(
            self.URL + "import-preview/", {"text": self.CSV}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["total_rows"], 3)
        self.assertEqual(resp.data["valid"], 2)
        self.assertEqual(resp.data["to_add"], 1)
        self.assertEqual(resp.data["do_not_message"], 1)
        self.assertEqual(resp.data["already_customers"], 1)
        self.assertEqual(resp.data["invalid"], 1)
        self.assertEqual(resp.data["invalid_rows"][0]["row"], 4)
        self.assertEqual(SmsContactList.objects.count(), 0)

    def test_preview_and_create_accept_a_file_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "c.csv", self.CSV.encode("utf-8-sig"), content_type="text/csv")
        resp = self.client.post(
            self.URL + "import-preview/", {"file": upload},
            format="multipart")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["valid"], 2)
        upload.seek(0)
        made = self.client.post(
            self.URL, {"name": "From file", "file": upload,
                       "consent_confirmed": "true"}, format="multipart")
        self.assertEqual(made.status_code, 201, made.data)
        self.assertEqual(made.data["contact_count"], 2)

    def test_preview_and_create_accept_an_excel_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "c.xlsx", _xlsx_bytes([
                ["phone", "name"], ["01711000001", "Rina"],
                ["01711000002", "Sam"]]),
            content_type="application/vnd.openxmlformats-officedocument."
                         "spreadsheetml.sheet")
        resp = self.client.post(
            self.URL + "import-preview/", {"file": upload},
            format="multipart")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["valid"], 2)
        upload.seek(0)
        made = self.client.post(
            self.URL, {"name": "From Excel", "file": upload,
                       "consent_confirmed": "true"}, format="multipart")
        self.assertEqual(made.status_code, 201, made.data)
        self.assertEqual(made.data["contact_count"], 2)

    def test_create_records_the_list_the_author_and_the_report(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["contact_count"], 2)
        self.assertEqual(resp.data["created_by"], self.staff.id)
        self.assertTrue(resp.data["consent_confirmed"])
        self.assertEqual(resp.data["import"]["invalid"], 1)
        pk = resp.data["id"]
        contacts = self.client.get(f"{self.URL}{pk}/contacts/")
        self.assertEqual(contacts.data["count"], 2)
        found = self.client.get(f"{self.URL}{pk}/contacts/?search=sam")
        self.assertEqual([c["phone"] for c in found.data["results"]],
                         ["+8801711000002"])

    def test_create_validation(self):
        self.assertEqual(
            self._create(consent_confirmed=False).status_code, 400)
        no_consent = self.client.post(
            self.URL, {"name": "x", "text": self.CSV}, format="json")
        self.assertEqual(no_consent.status_code, 400)
        self.assertEqual(self._create(text="bad\nworse").status_code, 400)
        self.assertEqual(self._create(name="  ").status_code, 400)
        self.assertEqual(self._create().status_code, 201)
        self.assertEqual(self._create(name="EVENT").status_code, 400)

    def test_numbers_on_the_do_not_message_list_are_not_imported(self):
        from sms_api.models import SmsDoNotMessage
        SmsDoNotMessage.objects.create(phone="+8801711000001")
        resp = self._create()
        self.assertEqual(resp.data["contact_count"], 1)
        self.assertEqual(resp.data["import"]["do_not_message"], 1)

    def test_append_adds_only_new_numbers(self):
        pk = self._create().data["id"]
        text = "01711000002,Sam\n01711000003,Lia\n"
        preview = self.client.post(
            f"{self.URL}{pk}/import-preview/", {"text": text}, format="json")
        self.assertEqual(preview.data["already_in_list"], 1)
        self.assertEqual(preview.data["to_add"], 1)
        refused = self.client.post(
            f"{self.URL}{pk}/import/", {"text": text}, format="json")
        self.assertEqual(refused.status_code, 400)
        done = self.client.post(
            f"{self.URL}{pk}/import/",
            {"text": text, "consent_confirmed": True}, format="json")
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(
            self.client.get(f"{self.URL}{pk}/").data["contact_count"], 3)

    def test_each_import_records_who_when_and_which_source(self):
        from sms_api.models import SmsContact, SmsContactList
        pk = self._create().data["id"]
        other = self._user("ctc-other", ["view", "add", "change"])
        first = SmsContact.objects.get(phone="+8801711000001")
        self.assertEqual(first.consent_source, "sheet")
        self.assertEqual(first.consent_confirmed_by, self.staff)
        self.assertIsNotNone(first.consent_confirmed_at)

        self.client.force_authenticate(user=other)
        done = self.client.post(
            f"{self.URL}{pk}/import/",
            {"text": "01711000003,Lia\n", "consent_confirmed": True,
             "source": "stall sign-up"}, format="json")
        self.assertEqual(done.status_code, 200, done.data)
        added = SmsContact.objects.get(phone="+8801711000003")
        self.assertEqual(added.consent_source, "stall sign-up")
        self.assertEqual(added.consent_confirmed_by, other)
        self.assertIsNotNone(added.consent_confirmed_at)
        # Earlier contacts keep their own record; the list its source.
        first.refresh_from_db()
        self.assertEqual(first.consent_source, "sheet")
        self.assertEqual(first.consent_confirmed_by, self.staff)
        self.assertEqual(SmsContactList.objects.get(pk=pk).source, "sheet")

        # No source given: the list's own source is recorded.
        self.client.post(
            f"{self.URL}{pk}/import/",
            {"text": "01711000004\n", "consent_confirmed": True},
            format="json")
        self.assertEqual(
            SmsContact.objects.get(phone="+8801711000004").consent_source,
            "sheet")

    def test_delete_is_refused_while_a_campaign_uses_it(self):
        from sms_api.models import SmsCampaign, SmsContact, SmsContactList
        pk = self._create().data["id"]
        campaign = SmsCampaign.objects.create(
            name="Uses it", message="Hi", audience_type="NONE")
        campaign.contact_lists.add(SmsContactList.objects.get(pk=pk))
        blocked = self.client.delete(f"{self.URL}{pk}/")
        self.assertEqual(blocked.status_code, 400)
        campaign.status = "COMPLETED"
        campaign.save()
        self.assertEqual(self.client.delete(f"{self.URL}{pk}/").status_code,
                         204)
        row = SmsContactList.objects.get(pk=pk)
        self.assertFalse(row.is_active)
        self.assertEqual(SmsContact.objects.filter(contact_list=row).count(),
                         0)
        self.assertEqual(self.client.get(f"{self.URL}{pk}/").status_code, 404)
        # The name stays taken.
        self.assertEqual(self._create().status_code, 400)

    def test_permissions(self):
        pk = self._create().data["id"]
        viewer = APIClient()
        viewer.force_authenticate(user=self._user("ctc-view", ["view"]))
        self.assertEqual(viewer.get(self.URL).status_code, 200)
        self.assertEqual(self._as(viewer, "post", self.URL).status_code, 403)
        adder = APIClient()
        adder.force_authenticate(user=self._user("ctc-add", ["view", "add"]))
        body = {"text": "01711000009", "consent_confirmed": True}
        self.assertEqual(
            adder.post(f"{self.URL}{pk}/import/", body,
                       format="json").status_code, 403)
        self.assertEqual(
            adder.post(f"{self.URL}{pk}/import-preview/", body,
                       format="json").status_code, 403)
        self.assertEqual(adder.delete(f"{self.URL}{pk}/").status_code, 403)
        customer = User.objects.create_user(
            username="ctc-cust", email="ctc-cust@example.com",
            password="TestPass123!", role="CUSTOMER")
        cust = APIClient()
        cust.force_authenticate(user=customer)
        self.assertEqual(cust.get(self.URL).status_code, 403)
        self.assertIn(APIClient().get(self.URL).status_code, (401, 403))

    def _as(self, client, method, url):
        return getattr(client, method)(
            url, {"name": "n", "text": "01711000009",
                  "consent_confirmed": True}, format="json")

    def test_do_not_message_api(self):
        from sms_api.models import SmsDoNotMessage
        dnm = APIClient()
        dnm.force_authenticate(user=self._user(
            "dnm-staff", ["view", "add", "delete"],
            model="smsdonotmessage"))
        made = dnm.post(
            self.DNM, {"phone": "01711000005", "note": "asked to stop"},
            format="json")
        self.assertEqual(made.status_code, 201, made.data)
        self.assertEqual(made.data["phone"], "+8801711000005")
        self.assertEqual(made.data["created_by"], dnm_user_id(dnm))
        again = dnm.post(
            self.DNM, {"phone": "+88 017-1100 0005"}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(dnm.post(
            self.DNM, {"phone": "abc"}, format="json").status_code, 400)
        listing = dnm.get(self.DNM + "?search=0005")
        self.assertEqual(listing.data["count"], 1)
        self.assertEqual(
            dnm.delete(f"{self.DNM}{made.data['id']}/").status_code, 204)
        self.assertEqual(SmsDoNotMessage.objects.count(), 0)
        noperm = APIClient()
        noperm.force_authenticate(user=self.staff)
        self.assertEqual(noperm.get(self.DNM).status_code, 403)


def dnm_user_id(client):
    return client.handler._force_user.id


@override_settings(SMS_CAMPAIGN_BATCH_SIZE=10, SMS_CAMPAIGN_BATCH_INTERVAL=60)
class SmsCampaignContactListTest(TestCase):
    """Imported lists as a campaign audience (issue #708)."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username="cl-staff", email="cl-staff@example.com",
            password="TestPass123!", role="STAFF")
        for target in (DELAY, CAMPAIGN_DELAY):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def campaign(self, lists=(), audience="NONE", message="Hi {first_name}!"):
        from sms_api.models import SmsCampaign
        campaign = SmsCampaign.objects.create(
            name="Imported", message=message, audience_type=audience,
            created_by=self.staff)
        campaign.contact_lists.set(lists)
        return campaign

    def audience(self, campaign):
        from collections import Counter
        from sms_api.services import campaign as svc
        skipped = Counter()
        return list(svc.iter_audience(campaign, skipped)), dict(skipped)

    def run_all(self, campaign):
        from sms_api.services import campaign as svc
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)

    def test_contacts_are_sent_end_to_end_with_their_name(self):
        from sms_api.constants import CampaignStatus
        contacts = make_contact_list("L", [
            ("+8801711000001", "Rina Akter"), ("+8801711000002", "")])
        campaign = self.campaign([contacts], message="Hi {first_name}|{full_name}")
        self.run_all(campaign)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.COMPLETED)
        logs = {l.recipient: l for l in SmsLog.objects.all()}
        self.assertEqual(
            logs["+8801711000001"].message, "Hi Rina|Rina Akter")
        self.assertEqual(
            logs["+8801711000002"].message, "Hi Customer|Customer")
        self.assertEqual(logs["+8801711000001"].sms_type, SmsType.CAMPAIGN)
        self.assertIsNone(logs["+8801711000001"].related_user)
        recipient = campaign.recipients.get(phone="+8801711000001")
        self.assertTrue(recipient.is_imported)
        self.assertEqual(recipient.contact_list_id, contacts.pk)

    def test_a_customer_wins_over_a_contact_with_the_same_number(self):
        customer = make_customer(1, "+8801711000001", first_name="Real")
        contacts = make_contact_list("L", [
            ("+8801711000001", "Imported"), ("+8801711000002", "Other")])
        rows, skipped = self.audience(
            self.campaign([contacts], audience="ALL"))
        self.assertEqual(
            [(e.phone, e.first_name) for e in rows],
            [("+8801711000001", "Real"), ("+8801711000002", "Other")])
        self.assertEqual(rows[0].user.pk, customer.user_id)
        self.assertEqual(skipped, {"DUPLICATE": 1})

    def test_a_customer_opt_out_blocks_the_same_number_in_a_list(self):
        make_customer(1, "", profile_phone="01711000001", opt_out=True)
        contacts = make_contact_list("L", [("+8801711000001", "X")])
        rows, skipped = self.audience(self.campaign([contacts]))
        self.assertEqual(rows, [])
        self.assertEqual(skipped, {"OPTED_OUT": 1})

    def test_do_not_message_blocks_customers_and_contacts(self):
        from sms_api.models import SmsDoNotMessage
        make_customer(1, "+8801711000001")
        contacts = make_contact_list("L", [
            ("+8801711000002", "X"), ("+8801711000003", "Y")])
        SmsDoNotMessage.objects.create(phone="+8801711000001")
        SmsDoNotMessage.objects.create(phone="+8801711000002")
        rows, skipped = self.audience(
            self.campaign([contacts], audience="ALL"))
        self.assertEqual([e.phone for e in rows], ["+8801711000003"])
        self.assertEqual(skipped, {"DO_NOT_MESSAGE": 2})

    def test_do_not_message_added_after_the_start_is_honoured(self):
        from sms_api.models import SmsDoNotMessage
        from sms_api.services import campaign as svc
        contacts = make_contact_list("L", [
            ("+8801711000001", "A"), ("+8801711000002", "B")])
        campaign = self.campaign([contacts])
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        SmsDoNotMessage.objects.create(phone="+8801711000002")
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        self.assertEqual(
            list(SmsLog.objects.values_list("recipient", flat=True)),
            ["+8801711000001"])
        skipped = campaign.recipients.get(phone="+8801711000002")
        self.assertEqual(skipped.skip_reason, "DO_NOT_MESSAGE")

    def test_a_late_customer_opt_out_stops_an_imported_number(self):
        from sms_api.services import campaign as svc
        late = make_customer(1, "+8801711000001")
        contacts = make_contact_list("L", [("+8801711000002", "B")])
        campaign = self.campaign([contacts])
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        late.user.phone = "+8801711000002"
        late.user.save()
        late.sms_marketing_opt_out = True
        late.save()
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        self.assertEqual(SmsLog.objects.count(), 0)
        self.assertEqual(
            campaign.recipients.get().skip_reason, "OPTED_OUT")

    def test_audience_rules_for_lists(self):
        from rest_framework.exceptions import ValidationError
        from sms_api.services import campaign as svc
        empty = self.campaign([])
        with self.assertRaises(ValidationError):
            svc.start_campaign(empty.pk, self.staff)
        gone = make_contact_list("Gone", [("+8801711000001", "A")],
                                 active=False)
        only_gone = self.campaign([gone])
        with self.assertRaises(ValidationError):
            svc.start_campaign(only_gone.pk, self.staff)

    def test_preview_counts_customers_and_lists_separately(self):
        from sms_api.services import campaign as svc
        make_customer(1, "+8801711000001")
        contacts = make_contact_list("L", [
            ("+8801711000002", "B"), ("+8801711000003", "C")])
        out = svc.preview_campaign(self.campaign([contacts], audience="ALL"))
        self.assertEqual(
            (out["recipients"], out["from_customers"], out["from_lists"]),
            (3, 1, 2))

    def test_sent_history_survives_a_deleted_list(self):
        from sms_api.models import SmsCampaignRecipient
        from sms_api.services import contacts as svc
        contacts = make_contact_list("L", [("+8801711000001", "Rina")])
        campaign = self.campaign([contacts])
        self.run_all(campaign)
        svc.delete_contact_list(contacts, self.staff)
        recipient = SmsCampaignRecipient.objects.get(campaign=campaign)
        self.assertEqual(recipient.phone, "+8801711000001")
        self.assertEqual(recipient.name, "Rina")
        # A deleted list is soft-deleted, so the link remains but the
        # recipient keeps its own copy of the number and name.
        self.assertFalse(recipient.contact_list.is_active)
        self.assertEqual(SmsLog.objects.count(), 1)

    def test_campaign_api_audience_validation(self):
        staff = User.objects.create_user(
            username="cl-api", email="cl-api@example.com",
            password="TestPass123!", role="STAFF")
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api",
            codename__in=["view_smscampaign", "add_smscampaign",
                          "change_smscampaign"]))
        client = APIClient()
        client.force_authenticate(user=staff)
        contacts = make_contact_list("L", [("+8801711000001", "A")])
        url = "/api/v1/sms-campaigns/"
        base = {"name": "x", "message": "Hi"}
        none_without = client.post(
            url, {**base, "audience_type": "NONE"}, format="json")
        self.assertEqual(none_without.status_code, 400)
        ok = client.post(url, {
            **base, "audience_type": "NONE",
            "contact_lists": [contacts.pk]}, format="json")
        self.assertEqual(ok.status_code, 201, ok.data)
        self.assertEqual(ok.data["contact_lists"], [contacts.pk])
        both = client.post(url, {
            **base, "audience_type": "ALL",
            "contact_lists": [contacts.pk]}, format="json")
        self.assertEqual(both.status_code, 201, both.data)
        self.assertEqual(
            client.post(url, {**base, "contact_lists": [999]},
                        format="json").status_code, 400)


class SmsContactSafetyTest(TestCase):
    """Pasted numbers never become names; do-not-message always matches."""

    def test_several_numbers_on_one_line_are_separate_contacts(self):
        from sms_api.services.contacts import parse_contacts
        for text in ("01711000001, 01711000002, 01711000003",
                     "01711000001\t01711000002\t01711000003",
                     "01711000001 ; 01711000002 ; 01711000003"):
            out = parse_contacts(text)
            self.assertEqual(
                out["rows"],
                [("+8801711000001", ""), ("+8801711000002", ""),
                 ("+8801711000003", "")], msg=repr(text))

    def test_a_number_is_never_kept_as_a_name(self):
        from sms_api.services.contacts import parse_contacts
        out = parse_contacts("phone,name\n01711000001,01711000002\n")
        self.assertEqual(out["rows"], [("+8801711000001", "")])
        out = parse_contacts("01711000001,Rina 2\n")
        self.assertEqual(out["rows"], [("+8801711000001", "Rina 2")])

    def test_do_not_message_is_stored_in_one_form(self):
        from collections import Counter
        from sms_api.models import SmsDoNotMessage
        from sms_api.services import campaign as svc
        # Saved the way the Django admin would: exactly as typed.
        entry = SmsDoNotMessage(phone="01711000005")
        entry.save()
        self.assertEqual(entry.phone, "+8801711000005")
        contacts = make_contact_list("L", [("+8801711000005", "X")])
        from sms_api.models import SmsCampaign
        campaign = SmsCampaign.objects.create(
            name="c", message="Hi", audience_type="NONE")
        campaign.contact_lists.add(contacts)
        skipped = Counter()
        self.assertEqual(list(svc.iter_audience(campaign, skipped)), [])
        self.assertEqual(dict(skipped), {"DO_NOT_MESSAGE": 1})

    def test_a_short_or_stripped_number_is_refused(self):
        from rest_framework.exceptions import ValidationError
        from sms_api.services import contacts
        for bad in ("1711000005", "12345", "abc"):
            with self.assertRaises(ValidationError, msg=bad):
                contacts.add_do_not_message(bad, "", None)


class SmsImportLeadingZeroTest(TestCase):
    """The opt-in 'add the missing leading 0' import option (issue #712)."""

    URL = "/api/v1/sms-contact-lists/"
    STRIPPED = "phone,name\n1703813881,Shompa\n01623876874,Sultana\n"

    def setUp(self):
        self.staff = User.objects.create_user(
            username="lz-staff", email="lz-staff@example.com",
            password="TestPass123!", role="STAFF")
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api",
            codename__in=["view_smscontactlist", "add_smscontactlist",
                          "change_smscontactlist"]))
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def parse(self, text, flag):
        from sms_api.services.contacts import parse_contacts
        return parse_contacts(text, flag)

    def test_off_by_default_a_stripped_number_is_invalid(self):
        out = self.parse(self.STRIPPED, False)
        self.assertEqual(out["rows"], [("+8801623876874", "Sultana")])
        self.assertEqual(out["invalid_total"], 1)
        self.assertEqual(out["leading_zero_added"], 0)

    def test_on_only_stripped_numbers_are_corrected(self):
        out = self.parse(
            "phone\n1703813881\n01623876874\n+8801521205142\n"
            "abc\n12345\n8801728449587\n", True)
        self.assertEqual(
            [p for p, _ in out["rows"]],
            ["+8801703813881", "+8801623876874", "+8801521205142",
             "+8801728449587"])
        # Only the stripped one was saved by the option.
        self.assertEqual(out["leading_zero_added"], 1)
        self.assertEqual([i["value"] for i in out["invalid"]],
                         ["abc", "12345"])

    def test_a_corrected_number_still_counts_as_a_duplicate(self):
        out = self.parse("1703813881\n01703813881\n", True)
        self.assertEqual(out["rows"], [("+8801703813881", "")])
        self.assertEqual(out["duplicates"], 1)
        self.assertEqual(out["leading_zero_added"], 1)

    @override_settings(USER_PHONE_PATTERN=r"^\+44\d{10}$",
                       USER_PHONE_LOGIN_PREFIX="+44")
    def test_a_deployment_whose_numbers_take_no_zero_gets_no_correction(self):
        out = self.parse("7123456789\n", True)
        self.assertEqual(out["rows"], [])
        self.assertEqual(out["leading_zero_added"], 0)

    def test_preview_create_and_append_accept_the_flag(self):
        preview = self.client.post(
            self.URL + "import-preview/",
            {"text": self.STRIPPED, "add_leading_zero": "true"},
            format="multipart")
        self.assertEqual(preview.status_code, 200, preview.data)
        self.assertEqual(preview.data["to_add"], 2)
        self.assertEqual(preview.data["leading_zero_added"], 1)
        self.assertEqual(preview.data["invalid"], 0)
        plain = self.client.post(
            self.URL + "import-preview/", {"text": self.STRIPPED},
            format="json")
        self.assertEqual(plain.data["to_add"], 1)
        self.assertEqual(plain.data["invalid"], 1)
        made = self.client.post(self.URL, {
            "name": "Stripped", "text": self.STRIPPED,
            "consent_confirmed": True, "add_leading_zero": True},
            format="json")
        self.assertEqual(made.status_code, 201, made.data)
        self.assertEqual(made.data["contact_count"], 2)
        self.assertEqual(made.data["import"]["leading_zero_added"], 1)
        pk = made.data["id"]
        more = {"text": "1521205142,Rezaul", "consent_confirmed": True}
        self.assertEqual(self.client.post(
            f"{self.URL}{pk}/import/", more, format="json").status_code, 400)
        more["add_leading_zero"] = True
        done = self.client.post(
            f"{self.URL}{pk}/import/", more, format="json")
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(done.data["leading_zero_added"], 1)
        self.assertEqual(
            self.client.get(f"{self.URL}{pk}/").data["contact_count"], 3)


class SmsListAndDoNotMessageSummaryTest(TestCase):
    """The lists and do-not-message summaries (issue #767)."""

    LISTS = "/api/v1/sms-contact-lists/summary/"
    BLOCKED = "/api/v1/sms-do-not-message/summary/"

    def setUp(self):
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="lsum@example.com", email="lsum@example.com",
            password="TestPass123!", role="STAFF")
        self.client.force_authenticate(user=self.staff)

    def _grant(self, *codenames):
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api", codename__in=codenames))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)

    def test_both_need_their_view_permission(self):
        self.assertEqual(
            self.client.get(self.LISTS).status_code,
            status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.get(self.BLOCKED).status_code,
            status.HTTP_403_FORBIDDEN)
        self._grant("view_smscontactlist")
        self.assertEqual(
            self.client.get(self.LISTS).status_code, status.HTTP_200_OK)
        self.assertEqual(
            self.client.get(self.BLOCKED).status_code,
            status.HTTP_403_FORBIDDEN)

    def test_list_summary_counts_active_lists_and_their_numbers(self):
        self._grant("view_smscontactlist")
        make_contact_list(
            "One", [("+8801711000001", "A"), ("+8801711000002", "B")])
        make_contact_list("Two", [("+8801711000001", "A")])
        make_contact_list(
            "Deleted", [("+8801711000003", "C")], active=False)
        response = self.client.get(self.LISTS)
        self.assertEqual(response.data, {"lists": 2, "contacts": 3})

    def test_list_summary_is_zero_when_empty(self):
        self._grant("view_smscontactlist")
        self.assertEqual(
            self.client.get(self.LISTS).data, {"lists": 0, "contacts": 0})

    def test_do_not_message_summary(self):
        from sms_api.models import SmsDoNotMessage
        self._grant("view_smsdonotmessage")
        SmsDoNotMessage.objects.create(phone="+8801711000001")
        SmsDoNotMessage.objects.create(phone="+8801711000002")
        make_customer(1, phone="+8801711000011", opt_out=True)
        make_customer(2, phone="+8801711000012", opt_out=True, active=False)
        make_customer(3, phone="+8801711000013")
        response = self.client.get(self.BLOCKED)
        self.assertEqual(
            response.data, {"blocked": 2, "customers_opted_out": 1})


class SmsCampaignStalledTest(TestCase):
    """A campaign whose dispatcher is overdue is flagged (issue #777)."""

    LIST = "/api/v1/sms-campaigns/"
    SUMMARY = "/api/v1/sms-campaigns/summary/"

    def setUp(self):
        from sms_api.models import SmsCampaign

        self.SmsCampaign = SmsCampaign
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="stall@example.com", email="stall@example.com",
            password="TestPass123!", role="STAFF")
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sms_api",
            codename="view_smscampaign"))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)
        self.now = timezone.now()

    def make(self, name, **fields):
        return self.SmsCampaign.objects.create(
            name=name, message="Hi", **fields)

    def row(self, campaign):
        data = self.client.get(f"{self.LIST}{campaign.pk}/").data
        return data["stalled"], data["overdue_seconds"]

    def test_sending_with_an_overdue_batch_is_stalled(self):
        late = self.make("late", status="SENDING",
                         next_batch_at=self.now - timedelta(minutes=20))
        stalled, overdue = self.row(late)
        self.assertTrue(stalled)
        self.assertGreaterEqual(overdue, 20 * 60 - 5)

    def test_normal_lateness_is_not_stalled(self):
        ok = self.make("ok", status="SENDING",
                       next_batch_at=self.now - timedelta(seconds=90))
        self.assertEqual(self.row(ok), (False, None))

    def test_scheduled_past_its_time_is_stalled(self):
        missed = self.make("missed", status="SCHEDULED",
                           scheduled_at=self.now - timedelta(minutes=30))
        self.assertTrue(self.row(missed)[0])
        future = self.make("future", status="SCHEDULED",
                           scheduled_at=self.now + timedelta(hours=1))
        self.assertEqual(self.row(future), (False, None))

    def test_other_statuses_are_never_stalled(self):
        old = self.now - timedelta(days=1)
        for status_value in ("DRAFT", "COMPLETED", "CANCELLED"):
            campaign = self.make(status_value, status=status_value,
                                 next_batch_at=old, scheduled_at=old)
            self.assertEqual(self.row(campaign), (False, None))

    @override_settings(SMS_CAMPAIGN_STALL_AFTER=3600)
    def test_threshold_is_a_setting(self):
        campaign = self.make("late", status="SENDING",
                             next_batch_at=self.now - timedelta(minutes=20))
        self.assertEqual(self.row(campaign), (False, None))

    def test_summary_counts_stalled(self):
        self.make("late", status="SENDING",
                  next_batch_at=self.now - timedelta(minutes=20))
        self.make("missed", status="SCHEDULED",
                  scheduled_at=self.now - timedelta(minutes=30))
        self.make("ok", status="SENDING",
                  next_batch_at=self.now - timedelta(seconds=30))
        data = self.client.get(self.SUMMARY).data
        self.assertEqual(data["stalled"], 2)

    def test_summary_without_campaigns_has_no_stalled(self):
        self.assertEqual(self.client.get(self.SUMMARY).data["stalled"], 0)
