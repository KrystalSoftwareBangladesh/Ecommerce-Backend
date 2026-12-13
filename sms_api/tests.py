# sms_api/tests.py
import re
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
