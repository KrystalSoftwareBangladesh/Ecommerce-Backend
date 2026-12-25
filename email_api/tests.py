from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.template import TemplateSyntaxError
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from email_api.constants import EmailStatus, EmailType
from email_api.models.email_log import EmailLog
from email_api.services.email import (
    EmailService,
    recover_stale_email_logs,
)
from email_api.tasks import send_email_task


DELAY = "email_api.tasks.send_email_task.delay"
SEND = "email_api.tasks.EmailService.send"


class EmailTestBase(TestCase):
    def _log(self, status=EmailStatus.PENDING, metadata=None, age=None):
        email_log = EmailLog.objects.create(
            email_type=EmailType.ORDER_CONFIRMATION,
            status=status,
            recipient="customer@example.com",
            sender="shop@example.com",
            subject="Order",
            metadata=metadata or {},
        )
        if age is not None:
            # update() bypasses auto_now so the log looks stale.
            EmailLog.objects.filter(pk=email_log.pk).update(
                updated_at=timezone.now() - age
            )
        return email_log


class QueueTest(EmailTestBase):
    def test_persisted_context_is_json_safe(self):
        with mock.patch(DELAY) as delay, \
                self.captureOnCommitCallbacks(execute=True):
            email_log = EmailService.queue(
                email_type=EmailType.ORDER_CONFIRMATION,
                recipient="customer@example.com",
                context={"total_amount": Decimal("1060.00")},
                persist_context=True,
            )
        email_log.refresh_from_db()
        self.assertEqual(
            email_log.metadata["context"], {"total_amount": "1060.00"}
        )
        delay.assert_called_once_with(
            email_log.id, {"total_amount": "1060.00"}
        )

    def test_context_is_not_stored_by_default(self):
        with mock.patch(DELAY), \
                self.captureOnCommitCallbacks(execute=True):
            email_log = EmailService.queue(
                email_type=EmailType.PASSWORD_RESET,
                recipient="customer@example.com",
                context={"reset_url": "https://example.com/secret"},
            )
        email_log.refresh_from_db()
        self.assertNotIn("context", email_log.metadata)

    def test_dispatch_failure_leaves_log_pending_with_reason(self):
        with mock.patch(DELAY, side_effect=ConnectionError("down")):
            with self.assertRaises(ConnectionError):
                with self.captureOnCommitCallbacks(execute=True):
                    email_log = EmailService.queue(
                        email_type=EmailType.ORDER_CONFIRMATION,
                        recipient="customer@example.com",
                        context={},
                        persist_context=True,
                    )
        email_log = EmailLog.objects.get()
        self.assertEqual(email_log.status, EmailStatus.PENDING)
        self.assertIn("Dispatch failed", email_log.error_message)


class SendTaskTest(EmailTestBase):
    def test_sends_once_even_if_task_runs_twice(self):
        email_log = self._log()
        with mock.patch(SEND) as send:
            send_email_task.apply(args=(email_log.id, {}))
            send_email_task.apply(args=(email_log.id, {}))
        send.assert_called_once()

    def test_does_not_resend_sent_or_failed_logs(self):
        for status in (EmailStatus.SENT, EmailStatus.FAILED):
            email_log = self._log(status=status)
            with mock.patch(SEND) as send:
                send_email_task.apply(args=(email_log.id, {}))
            send.assert_not_called()
            email_log.refresh_from_db()
            self.assertEqual(email_log.status, status)

    def test_render_error_marks_log_failed(self):
        email_log = self._log()
        with mock.patch(SEND, side_effect=TemplateSyntaxError("bad")):
            result = send_email_task.apply(args=(email_log.id, {}))
        self.assertTrue(result.failed())
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.FAILED)
        self.assertIn("TemplateSyntaxError", email_log.error_message)


class EmailFooterTest(EmailTestBase):
    def _html(self):
        from django.core import mail

        email_log = self._log()
        context = {"customer_name": "Karim", "invoice_number": "INV-1"}
        EmailService.send(email_log, context)
        return mail.outbox[-1].alternatives[0][0]

    def test_footer_defaults_to_current_company_name(self):
        self.assertIn("Best Technology BD. All rights reserved.", self._html())

    def test_footer_uses_the_company_name_setting(self):
        with self.settings(EMAIL_FOOTER_COMPANY_NAME="Zayrah Life"):
            html = self._html()

        self.assertIn("Zayrah Life. All rights reserved.", html)
        self.assertNotIn("Best Technology BD", html)

    def test_footer_prefers_the_company_settings_name(self):
        from meta_api.models import CompanySettings

        CompanySettings.objects.create(name="Best Computer Hub")
        with self.settings(EMAIL_FOOTER_COMPANY_NAME="Zayrah Life"):
            html = self._html()

        self.assertIn("Best Computer Hub. All rights reserved.", html)
        self.assertNotIn("Zayrah Life", html)


class RecoverStaleEmailLogsTest(EmailTestBase):
    stale = timedelta(hours=1)

    def test_stale_processing_is_failed_not_resent(self):
        email_log = self._log(
            status=EmailStatus.PROCESSING, age=self.stale
        )
        with mock.patch(DELAY) as delay:
            result = recover_stale_email_logs()
        delay.assert_not_called()
        self.assertEqual(result, {"redispatched": 0, "failed": 1})
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.FAILED)

    def test_stale_pending_with_context_is_redispatched_once(self):
        email_log = self._log(
            metadata={"context": {"invoice_number": "INV-1"}},
            age=self.stale,
        )
        with mock.patch(DELAY) as delay:
            first = recover_stale_email_logs()
            # The log was just touched, so it is no longer stale.
            second = recover_stale_email_logs()
        delay.assert_called_once_with(
            email_log.id, {"invoice_number": "INV-1"}
        )
        self.assertEqual(first, {"redispatched": 1, "failed": 0})
        self.assertEqual(second, {"redispatched": 0, "failed": 0})
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.PENDING)
        self.assertEqual(email_log.metadata["recovery_attempts"], 1)

    def test_stale_pending_without_context_is_failed(self):
        email_log = self._log(age=self.stale)
        with mock.patch(DELAY) as delay:
            recover_stale_email_logs()
        delay.assert_not_called()
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.FAILED)
        self.assertIn("no stored context", email_log.error_message)

    def test_gives_up_after_max_attempts(self):
        email_log = self._log(
            metadata={"context": {}, "recovery_attempts": 3},
            age=self.stale,
        )
        with mock.patch(DELAY) as delay:
            recover_stale_email_logs(max_attempts=3)
        delay.assert_not_called()
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.FAILED)

    def test_dispatch_failure_during_recovery_keeps_log_pending(self):
        email_log = self._log(metadata={"context": {}}, age=self.stale)
        with mock.patch(DELAY, side_effect=ConnectionError("down")):
            result = recover_stale_email_logs()
        self.assertEqual(result, {"redispatched": 1, "failed": 0})
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.PENDING)
        self.assertIn("Dispatch failed", email_log.error_message)

    def test_recent_logs_are_untouched(self):
        pending = self._log(metadata={"context": {}})
        processing = self._log(status=EmailStatus.PROCESSING)
        with mock.patch(DELAY) as delay:
            result = recover_stale_email_logs()
        delay.assert_not_called()
        self.assertEqual(result, {"redispatched": 0, "failed": 0})
        for email_log, status in (
            (pending, EmailStatus.PENDING),
            (processing, EmailStatus.PROCESSING),
        ):
            email_log.refresh_from_db()
            self.assertEqual(email_log.status, status)


class BeatScheduleTest(TestCase):
    def test_scheduled_tasks_are_registered(self):
        from EcommerceBackend.celery import app

        app.loader.import_default_modules()
        for name, entry in settings.CELERY_BEAT_SCHEDULE.items():
            with self.subTest(entry=name):
                self.assertIn(entry["task"], app.tasks)


# ── Order notifications ──────────────────────


class OrderNotificationTestBase(TestCase):
    def setUp(self):
        from account_api.models import AccountType, ChartOfAccount
        from customer_api.models import CustomerProfile
        from product_api.models import Product, ProductVariant
        from user_api.models import User

        self.staff_user = User.objects.create_user(
            username="notify-staff",
            email="notify-staff@example.com",
            password="test-pass-123",
            role="STAFF",
            first_name="Rina",
        )
        self.customer_user = User.objects.create_user(
            username="notify-customer",
            email="notify-customer@example.com",
            password="test-pass-123",
            role="CUSTOMER",
            first_name="Karim",
        )
        self.customer = CustomerProfile.objects.create(
            user=self.customer_user,
        )
        product = Product.objects.create(
            name="Notify Product",
            current_selling_price=Decimal("100.00"),
        )
        self.variant = ProductVariant.objects.create(
            product=product,
            sku="NOTIFY-001",
        )
        self.cash_account = ChartOfAccount.objects.create(
            name="Cash",
            account_type=AccountType.ASSET,
        )

    def _recipient(self, email, **kwargs):
        from email_api.models import OrderNotificationRecipient

        return OrderNotificationRecipient.objects.create(
            email=email, **kwargs
        )

    def _create_sale(self, channel=None):
        from datetime import date

        from sale_api.services import create_sale

        payload = {
            "customer": self.customer,
            "account": self.cash_account,
            "sale_date": date(2026, 11, 1),
            "discount_amount": Decimal("0.00"),
            "tax_amount": Decimal("0.00"),
            "items": [{
                "product_variant": self.variant,
                "quantity": 3,
                "unit_price": Decimal("100.00"),
                "line_total": Decimal("300.00"),
            }],
        }
        if channel:
            payload["channel"] = channel
        with mock.patch(DELAY), \
                self.captureOnCommitCallbacks(execute=True):
            return create_sale(self.staff_user, payload)

    def _notification_logs(self, email_type):
        return EmailLog.objects.filter(email_type=email_type)


class OrderPlacedNotificationTest(OrderNotificationTestBase):
    def test_new_sale_notifies_each_active_recipient(self):
        from django.utils import timezone as tz

        self._recipient("ops@example.com")
        self._recipient("warehouse@example.com")
        self._recipient("paused@example.com", is_active=False)
        self._recipient("gone@example.com", deleted_at=tz.now())

        with self.settings(FRONTEND_BASE_URL="https://shop.example/"):
            sale = self._create_sale()

        logs = self._notification_logs(
            EmailType.ORDER_PLACED_NOTIFICATION
        )
        self.assertEqual(
            sorted(logs.values_list("recipient", flat=True)),
            ["ops@example.com", "warehouse@example.com"],
        )
        log = logs.first()
        self.assertIsNone(log.related_user)
        self.assertEqual(log.metadata["sale_id"], sale.id)
        self.assertIn(sale.invoice_number, log.subject)
        context = log.metadata["context"]
        self.assertEqual(context["item_count"], 3)
        self.assertEqual(context["customer_name"], "Karim")
        self.assertEqual(
            context["order_admin_url"],
            f"https://shop.example/admin/orders/{sale.id}/",
        )

    def test_currency_comes_from_the_store_currency_setting(self):
        self._recipient("ops@example.com")
        self._create_sale()
        self._create_sale()
        with self.settings(STORE_CURRENCY="USD"):
            self._create_sale()

        currencies = [
            log.metadata["context"]["currency"]
            for log in self._notification_logs(
                EmailType.ORDER_PLACED_NOTIFICATION
            ).order_by("id")
        ]
        self.assertEqual(currencies, ["BDT", "BDT", "USD"])

    def test_no_recipients_queues_nothing(self):
        self._create_sale()

        self.assertFalse(
            self._notification_logs(
                EmailType.ORDER_PLACED_NOTIFICATION
            ).exists()
        )

    def test_requeue_does_not_duplicate(self):
        from email_api.services import queue_order_notifications

        self._recipient("ops@example.com")
        sale = self._create_sale()

        with mock.patch(DELAY), \
                self.captureOnCommitCallbacks(execute=True):
            queue_order_notifications(
                sale.id, EmailType.ORDER_PLACED_NOTIFICATION
            )

        self.assertEqual(
            self._notification_logs(
                EmailType.ORDER_PLACED_NOTIFICATION
            ).count(),
            1,
        )

    def test_queue_failure_does_not_break_the_sale(self):
        from sale_api.models import Sale

        self._recipient("ops@example.com")
        with mock.patch(
            "email_api.services.order_notification.EmailService.queue",
            side_effect=RuntimeError("boom"),
        ):
            sale = self._create_sale()

        self.assertTrue(Sale.objects.filter(pk=sale.pk).exists())


class OrderCancelledNotificationTest(OrderNotificationTestBase):
    def test_staff_cancellation_notifies_recipients(self):
        from sale_api.models import SaleStatus
        from sale_api.services import update_sale_status

        self._recipient("ops@example.com")
        sale = self._create_sale()

        with mock.patch(DELAY), \
                self.captureOnCommitCallbacks(execute=True):
            update_sale_status(
                self.staff_user, sale, SaleStatus.CANCELLED
            )

        log = self._notification_logs(
            EmailType.ORDER_CANCELLED_NOTIFICATION
        ).get()
        self.assertEqual(log.recipient, "ops@example.com")
        self.assertEqual(
            log.metadata["context"]["cancelled_by"], "staff (Rina)"
        )

    def test_customer_cancellation_notifies_recipients(self):
        from checkout_api.services import cancel_order
        from sale_api.models import Sale

        self._recipient("ops@example.com")
        sale = self._create_sale(channel=Sale.SaleChannel.WEBSITE)

        with mock.patch(DELAY), \
                self.captureOnCommitCallbacks(execute=True):
            cancel_order(user=self.customer_user, sale=sale)

        log = self._notification_logs(
            EmailType.ORDER_CANCELLED_NOTIFICATION
        ).get()
        self.assertEqual(
            log.metadata["context"]["cancelled_by"], "the customer"
        )


class OrderNotificationRecipientApiTest(TestCase):
    URL = "/api/v1/email/order-notification-recipients/"

    def setUp(self):
        from django.contrib.auth.models import Permission
        from rest_framework.test import APIClient

        from user_api.models import User

        self.client = APIClient()
        self.manager = User.objects.create_user(
            username="notify-manager",
            email="manager@example.com",
            password="test-pass-123",
            role="STAFF",
        )
        self.manager.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api",
            codename__endswith="ordernotificationrecipient",
        ))
        self.outsider = User.objects.create_user(
            username="notify-outsider",
            email="outsider@example.com",
            password="test-pass-123",
            role="STAFF",
        )

    def test_user_without_permission_is_forbidden(self):
        self.client.force_authenticate(self.outsider)

        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self.assertEqual(
            self.client.post(
                self.URL, {"email": "a@example.com"}
            ).status_code,
            403,
        )

    def test_create_normalizes_and_rejects_duplicates(self):
        self.client.force_authenticate(self.manager)

        response = self.client.post(
            self.URL, {"email": " Ops@Example.com ", "name": "Ops"}
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["email"], "ops@example.com")

        duplicate = self.client.post(self.URL, {"email": "OPS@example.com"})
        self.assertEqual(duplicate.status_code, 400)

    def test_delete_is_soft_and_email_can_be_added_again(self):
        from email_api.models import OrderNotificationRecipient

        self.client.force_authenticate(self.manager)
        created = self.client.post(self.URL, {"email": "ops@example.com"})

        deleted = self.client.delete(f"{self.URL}{created.data['id']}/")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get(self.URL).data["count"], 0)
        self.assertIsNotNone(
            OrderNotificationRecipient.objects.get(
                pk=created.data["id"]
            ).deleted_at
        )

        again = self.client.post(self.URL, {"email": "ops@example.com"})
        self.assertEqual(again.status_code, 201)

    def test_toggle_active(self):
        self.client.force_authenticate(self.manager)
        created = self.client.post(self.URL, {"email": "ops@example.com"})

        response = self.client.patch(
            f"{self.URL}{created.data['id']}/", {"is_active": False}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["is_active"])


class EmailVerificationCurrentEmailTest(TestCase):
    """A verification counts only for the email it was sent to (#779)."""

    def setUp(self):
        from user_api.models import User

        self.user = User.objects.create_user(
            username="cur-email", email="cur@example.com",
            password="TestPass123!")

    def test_create_records_the_email(self):
        from email_api.services.email_verification import (
            EmailVerificationService,
        )

        verification, _ = EmailVerificationService.create(self.user)
        self.assertEqual(verification.email, "cur@example.com")

    def test_verify_then_change_email(self):
        from email_api.services.email_verification import (
            EmailVerificationService, is_email_verified,
        )

        self.assertFalse(is_email_verified(self.user))
        _, token = EmailVerificationService.create(self.user)
        EmailVerificationService.verify(token)
        self.assertTrue(is_email_verified(self.user))
        self.user.email = "other@example.com"
        self.user.save(update_fields=["email"])
        self.assertFalse(is_email_verified(self.user))

    def test_no_email_is_never_verified(self):
        from email_api.services.email_verification import is_email_verified

        self.user.email = ""
        self.assertFalse(is_email_verified(self.user))


# ── Email templates ──────────────────────


class EmailTemplateServiceTest(TestCase):
    """Placeholder rendering, mirroring sms_api.services.templates."""

    def test_renders_the_placeholders(self):
        from django.test import override_settings

        from email_api.services import templates
        with override_settings(FRONTEND_BASE_URL="https://shop.example/"):
            text = templates.render_message(
                "Hi {first_name} ({full_name}) from {store}",
                first_name="Rina", full_name="Rina Akter")
        self.assertEqual(
            text, "Hi Rina (Rina Akter) from https://shop.example")

    def test_a_missing_name_becomes_customer(self):
        from email_api.services import templates
        self.assertEqual(
            templates.render_message("Hello {first_name}", first_name=None),
            "Hello Customer")
        self.assertEqual(
            templates.render_message("Hello {full_name}", full_name="  "),
            "Hello Customer")

    def test_render_for_user_uses_the_account_names(self):
        from user_api.models import User

        from email_api.services import templates
        user = User(first_name="Rina", last_name="Akter")
        self.assertEqual(
            templates.render_for_user("{first_name}|{full_name}", user),
            "Rina|Rina Akter")

    def test_a_value_that_looks_like_a_placeholder_is_not_expanded(self):
        from email_api.services import templates
        self.assertEqual(
            templates.render_message("Hi {first_name}", first_name="{store}"),
            "Hi {store}")

    def test_body_validation(self):
        from rest_framework.exceptions import ValidationError

        from email_api.services import templates
        self.assertEqual(
            templates.validate_template_body("Hi {first_name}!"),
            "Hi {first_name}!")
        for bad in ("", "   ", "Hi {nickname}", "Hi {first_name", "a } b",
                    "{0}", "{first_name.__class__}", "x" * 50001):
            with self.assertRaises(ValidationError, msg=bad):
                templates.validate_template_body(bad)

    def test_subject_validation(self):
        from rest_framework.exceptions import ValidationError

        from email_api.services import templates
        self.assertEqual(
            templates.validate_template_subject("Hi {first_name}!"),
            "Hi {first_name}!")
        for bad in ("", "   ", "Hi {nickname}", "x" * 256):
            with self.assertRaises(ValidationError, msg=bad):
                templates.validate_template_subject(bad)


class EmailTemplateApiTest(TestCase):
    """/api/v1/email-templates/, mirroring sms_api's SmsTemplateApiTest."""

    URL = "/api/v1/email-templates/"

    def setUp(self):
        from rest_framework.test import APIClient

        self.staff = self._user("etpl-staff", "view", "add", "change",
                                 "delete")
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def _user(self, username, *actions):
        from django.contrib.auth.models import Permission

        from user_api.models import User

        user = User.objects.create_user(
            username=username, email=f"{username}@example.com",
            password="TestPass123!", role="STAFF")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api",
            codename__in=[f"{a}_emailtemplate" for a in actions]))
        return user

    def _create(self, name="Big Sale", subject="A big sale!",
                body="Hi {first_name}, don't miss it."):
        return self.client.post(
            self.URL,
            {"name": name, "subject": subject, "body": body},
            format="json")

    def test_create_records_the_author(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["created_by"], self.staff.id)
        self.assertEqual(resp.data["subject"], "A big sale!")

    def test_unknown_placeholder_and_empty_fields_are_rejected(self):
        self.assertEqual(
            self._create(body="Hi {nickname}").status_code, 400)
        self.assertEqual(self._create(body="  ").status_code, 400)
        self.assertEqual(self._create(name="  ").status_code, 400)
        self.assertEqual(self._create(subject="  ").status_code, 400)

    def test_the_name_is_unique_ignoring_case_and_spaces(self):
        self.assertEqual(self._create().status_code, 201)
        self.assertEqual(self._create(name="big  SALE").status_code, 400)

    def test_a_deleted_template_keeps_its_name_taken(self):
        pk = self._create().data["id"]
        self.assertEqual(
            self.client.delete(f"{self.URL}{pk}/").status_code, 204)
        self.assertEqual(self._create().status_code, 400)

    def test_delete_is_a_soft_delete_and_hides_it(self):
        from email_api.models import EmailTemplate
        pk = self._create().data["id"]
        self.client.delete(f"{self.URL}{pk}/")
        row = EmailTemplate.objects.get(pk=pk)
        self.assertFalse(row.is_active)
        self.assertIsNotNone(row.deleted_at)
        self.assertEqual(
            self.client.get(f"{self.URL}{pk}/").status_code, 404)
        self.assertEqual(self.client.get(self.URL).data["count"], 0)

    def test_update_changes_the_text_and_can_keep_its_own_name(self):
        pk = self._create().data["id"]
        resp = self.client.patch(
            f"{self.URL}{pk}/",
            {"name": "Big Sale", "subject": "Still on!",
             "body": "Dear {full_name}"},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["body"], "Dear {full_name}")
        self.assertEqual(resp.data["subject"], "Still on!")

    def test_search(self):
        self._create(name="Eid", subject="Eid offer", body="Eid Mubarak")
        self._create(name="Sale", subject="Sale!", body="Big sale")
        resp = self.client.get(self.URL + "?search=eid")
        self.assertEqual([r["name"] for r in resp.data["results"]], ["Eid"])

    def test_permissions(self):
        from user_api.models import User

        from rest_framework.test import APIClient

        pk = self._create().data["id"]
        viewer = APIClient()
        viewer.force_authenticate(user=self._user("etpl-view", "view"))
        self.assertEqual(viewer.get(self.URL).status_code, 200)
        self.assertEqual(viewer.post(
            self.URL, {"name": "x", "subject": "y", "body": "z"},
            format="json").status_code, 403)
        self.assertEqual(
            viewer.delete(f"{self.URL}{pk}/").status_code, 403)
        customer = User.objects.create_user(
            username="etpl-cust", email="etpl-cust@example.com",
            password="TestPass123!", role="CUSTOMER")
        cust = APIClient()
        cust.force_authenticate(user=customer)
        self.assertEqual(cust.get(self.URL).status_code, 403)
        self.assertIn(APIClient().get(self.URL).status_code, (401, 403))

    def test_preview_renders_without_saving(self):
        from email_api.models import EmailTemplate
        resp = self.client.post(
            self.URL + "preview/",
            {"subject": "Hi {first_name}!",
             "body": "Hi {first_name} — bye", "first_name": "Rina"},
            format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["subject"], "Hi Rina!")
        self.assertEqual(resp.data["body"], "Hi Rina — bye")
        self.assertEqual(EmailTemplate.objects.count(), 0)

    def test_preview_falls_back_and_rejects_bad_placeholders(self):
        ok = self.client.post(
            self.URL + "preview/",
            {"subject": "Hi {full_name}", "body": "Hi {full_name}"},
            format="json")
        self.assertEqual(ok.data["subject"], "Hi Customer")
        bad = self.client.post(
            self.URL + "preview/",
            {"subject": "Hi", "body": "Hi {x}"}, format="json")
        self.assertEqual(bad.status_code, 400)


# ── Email do-not-message list ──────────────────────


class EmailContactsServiceTest(TestCase):
    """canonical_email / add_do_not_email, mirroring the SMS equivalent."""

    def test_canonical_email_strips_and_lowercases(self):
        from email_api.services.contacts import canonical_email
        self.assertEqual(
            canonical_email("  Rina@Example.com "), "rina@example.com")
        self.assertEqual(canonical_email("not-an-email"), "")
        self.assertEqual(canonical_email(""), "")

    def test_add_do_not_email_rejects_an_invalid_address(self):
        from rest_framework.exceptions import ValidationError
        from email_api.services import contacts
        for bad in ("", "not-an-email", "  "):
            with self.assertRaises(ValidationError, msg=bad):
                contacts.add_do_not_email(bad, "", None)

    def test_add_do_not_email_rejects_a_duplicate(self):
        from rest_framework.exceptions import ValidationError
        from email_api.services import contacts
        contacts.add_do_not_email("rina@example.com", "", None)
        with self.assertRaises(ValidationError):
            contacts.add_do_not_email("Rina@Example.com", "", None)

    def test_do_not_email_is_stored_in_one_form(self):
        from email_api.models import EmailDoNotMessage
        entry = EmailDoNotMessage(email="  Rina@Example.com ")
        entry.save()
        self.assertEqual(entry.email, "rina@example.com")


class EmailDoNotMessageApiTest(TestCase):
    """/api/v1/email-do-not-message/, mirroring SmsDoNotMessageViewSet."""

    URL = "/api/v1/email-do-not-message/"

    def setUp(self):
        from rest_framework.test import APIClient

        self.staff = self._user(
            "edn-staff", ["view", "add", "delete"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def _user(self, username, actions):
        from django.contrib.auth.models import Permission

        from user_api.models import User

        user = User.objects.create_user(
            username=username, email=f"{username}@example.com",
            password="TestPass123!", role="STAFF")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api",
            codename__in=[f"{a}_emaildonotmessage" for a in actions]))
        return user

    def test_create_blocks_the_address(self):
        resp = self.client.post(
            self.URL, {"email": "Rina@Example.com", "note": "unsub"},
            format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["email"], "rina@example.com")

    def test_a_duplicate_is_rejected(self):
        self.client.post(self.URL, {"email": "a@example.com"},
                          format="json")
        resp = self.client.post(self.URL, {"email": "A@Example.com"},
                                 format="json")
        self.assertEqual(resp.status_code, 400)

    def test_search_and_delete(self):
        pk = self.client.post(
            self.URL, {"email": "a@example.com"}, format="json").data["id"]
        self.client.post(self.URL, {"email": "b@example.com"},
                          format="json")
        resp = self.client.get(self.URL + "?search=a@example.com")
        self.assertEqual(
            [r["email"] for r in resp.data["results"]], ["a@example.com"])
        self.assertEqual(
            self.client.delete(f"{self.URL}{pk}/").status_code, 204)

    def test_permissions(self):
        from rest_framework.test import APIClient

        from user_api.models import User

        viewer = APIClient()
        viewer.force_authenticate(
            user=self._user("edn-view", ["view"]))
        self.assertEqual(viewer.get(self.URL).status_code, 200)
        self.assertEqual(viewer.post(
            self.URL, {"email": "x@example.com"},
            format="json").status_code, 403)
        customer = User.objects.create_user(
            username="edn-cust", email="edn-cust@example.com",
            password="TestPass123!", role="CUSTOMER")
        cust = APIClient()
        cust.force_authenticate(user=customer)
        self.assertEqual(cust.get(self.URL).status_code, 403)


class EmailDoNotMessageSummaryTest(TestCase):
    """GET .../email-do-not-message/summary/, mirroring the SMS one."""

    URL = "/api/v1/email-do-not-message/summary/"

    def setUp(self):
        from rest_framework.test import APIClient

        from user_api.models import User

        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="edn-sum", email="edn-sum@example.com",
            password="TestPass123!", role="STAFF")
        self.client.force_authenticate(user=self.staff)

    def _grant(self, *codenames):
        from django.contrib.auth.models import Permission

        from user_api.models import User

        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api", codename__in=codenames))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)

    def test_needs_its_view_permission(self):
        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self._grant("view_emaildonotmessage")
        self.assertEqual(self.client.get(self.URL).status_code, 200)

    def test_summary_counts_blocked_and_opted_out(self):
        from customer_api.models import CustomerProfile
        from email_api.models import EmailDoNotMessage
        from user_api.models import User

        self._grant("view_emaildonotmessage")
        EmailDoNotMessage.objects.create(email="a@example.com")
        EmailDoNotMessage.objects.create(email="b@example.com")

        active_opted_out = User.objects.create_user(
            username="edn-c1", email="edn-c1@example.com",
            password="TestPass123!", role="CUSTOMER")
        CustomerProfile.objects.create(
            user=active_opted_out, customer_type="WEBSITE",
            is_active=True, sms_marketing_opt_out=True)

        inactive_opted_out = User.objects.create_user(
            username="edn-c2", email="edn-c2@example.com",
            password="TestPass123!", role="CUSTOMER")
        CustomerProfile.objects.create(
            user=inactive_opted_out, customer_type="WEBSITE",
            is_active=False, sms_marketing_opt_out=True)

        not_opted_out = User.objects.create_user(
            username="edn-c3", email="edn-c3@example.com",
            password="TestPass123!", role="CUSTOMER")
        CustomerProfile.objects.create(
            user=not_opted_out, customer_type="WEBSITE", is_active=True)

        response = self.client.get(self.URL)
        self.assertEqual(
            response.data, {"blocked": 2, "customers_opted_out": 1})


# ── Email contact lists ──────────────────────


def make_email_contact_list(name, rows, user=None, active=True):
    """A contact list with `(email, name)` rows, saved directly."""
    from email_api.models import EmailContact, EmailContactList
    contact_list = EmailContactList.objects.create(
        name=name, source="test", consent_confirmed=True,
        created_by=user, is_active=active)
    EmailContact.objects.bulk_create([
        EmailContact(contact_list=contact_list, email=e, name=n)
        for e, n in rows])
    return contact_list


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


class EmailContactParseTest(TestCase):
    """The import parser, shared by preview and import."""

    def parse(self, text):
        from email_api.services import contacts
        return contacts.parse_contacts(text)

    def test_without_a_header_first_column_is_email_second_is_name(self):
        out = self.parse("rina@example.com,Rina Akter\nsam@example.com\n")
        self.assertEqual(out["rows"], [
            ("rina@example.com", "Rina Akter"), ("sam@example.com", "")])
        self.assertEqual(out["total_rows"], 2)

    def test_with_a_header_in_any_order_and_delimiter(self):
        out = self.parse(
            "Name;Email\nRina;rina@example.com\nSam;sam@example.com\n")
        self.assertEqual(out["rows"], [
            ("rina@example.com", "Rina"), ("sam@example.com", "Sam")])

    def test_invalid_rows_are_reported_and_skipped(self):
        out = self.parse(
            "email,name\nrina@example.com,Rina\nnot-an-email,Bad\n")
        self.assertEqual(out["rows"], [("rina@example.com", "Rina")])
        self.assertEqual(out["invalid_total"], 1)
        self.assertEqual(out["invalid"][0]["row"], 3)

    def test_duplicates_in_the_file_are_counted_once(self):
        out = self.parse(
            "rina@example.com\nRina@Example.com\nsam@example.com\n")
        self.assertEqual(
            out["rows"], [("rina@example.com", ""), ("sam@example.com", "")])
        self.assertEqual(out["duplicates"], 1)

    def test_a_blank_body_is_rejected(self):
        from rest_framework.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            self.parse("   ")


class EmailContactListServiceTest(TestCase):
    """create_contact_list / append_contacts / delete_contact_list."""

    def test_create_skips_do_not_email_and_reports_existing_customers(self):
        from email_api.models import EmailDoNotMessage
        from email_api.services import contacts

        EmailDoNotMessage.objects.create(email="blocked@example.com")
        from customer_api.models import CustomerProfile
        from user_api.models import User
        cust = User.objects.create_user(
            username="exist-cust", email="exist@example.com",
            password="TestPass123!", role="CUSTOMER")
        CustomerProfile.objects.create(
            user=cust, customer_type="WEBSITE", is_active=True)

        text = "a@example.com\nblocked@example.com\nexist@example.com\n"
        contact_list, report = contacts.create_contact_list(
            "Event", "sheet", True, text, None)
        self.assertEqual(report["to_add"], 2)
        self.assertEqual(report["do_not_message"], 1)
        self.assertEqual(report["already_customers"], 1)
        self.assertEqual(contact_list.contacts.count(), 2)

    def test_create_requires_consent(self):
        from rest_framework.exceptions import ValidationError
        from email_api.services import contacts
        with self.assertRaises(ValidationError):
            contacts.create_contact_list(
                "Event", "", False, "a@example.com\n", None)

    def test_create_with_no_valid_rows_is_rejected(self):
        from rest_framework.exceptions import ValidationError
        from email_api.services import contacts
        with self.assertRaises(ValidationError):
            contacts.create_contact_list(
                "Event", "", True, "not-an-email\n", None)

    def test_append_skips_addresses_already_in_the_list(self):
        from email_api.services import contacts
        contact_list = make_email_contact_list(
            "L", [("a@example.com", "A")])
        report = contacts.append_contacts(
            contact_list, True, "a@example.com\nb@example.com\n", None)
        self.assertEqual(report["already_in_list"], 1)
        self.assertEqual(report["to_add"], 1)
        self.assertEqual(contact_list.contacts.count(), 2)

    def test_delete_removes_the_list_and_its_contacts(self):
        from email_api.models import EmailContactList
        from email_api.services import contacts
        contact_list = make_email_contact_list(
            "L", [("a@example.com", "A")])
        contacts.delete_contact_list(contact_list, None)
        row = EmailContactList.objects.get(pk=contact_list.pk)
        self.assertFalse(row.is_active)
        self.assertEqual(row.contacts.count(), 0)


class EmailContactListApiTest(TestCase):
    """/api/v1/email-contact-lists/, mirroring SmsContactListViewSet."""

    URL = "/api/v1/email-contact-lists/"
    CSV = "email,name\na@example.com,Rina\nb@example.com,Sam\nbad,X\n"

    def setUp(self):
        from rest_framework.test import APIClient
        self.staff = self._user(
            "ectc-staff", ["view", "add", "change", "delete"])
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def _user(self, username, actions):
        from django.contrib.auth.models import Permission
        from user_api.models import User
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com",
            password="TestPass123!", role="STAFF")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api",
            codename__in=[f"{a}_emailcontactlist" for a in actions]))
        return user

    def _create(self, **extra):
        payload = {"name": "Event", "source": "sheet", "text": self.CSV,
                   "consent_confirmed": True}
        payload.update(extra)
        return self.client.post(self.URL, payload, format="json")

    def test_create_imports_and_reports(self):
        resp = self._create()
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["contact_count"], 2)
        self.assertEqual(resp.data["import"]["invalid"], 1)

    def test_preview_reports_without_saving(self):
        from email_api.models import EmailContactList, EmailDoNotMessage
        EmailDoNotMessage.objects.create(email="b@example.com")
        resp = self.client.post(
            self.URL + "import-preview/", {"text": self.CSV}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["total_rows"], 3)
        self.assertEqual(resp.data["valid"], 2)
        self.assertEqual(resp.data["to_add"], 1)
        self.assertEqual(resp.data["do_not_message"], 1)
        self.assertEqual(resp.data["invalid"], 1)
        self.assertEqual(EmailContactList.objects.count(), 0)

    def test_preview_and_create_accept_a_file_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "c.csv", self.CSV.encode("utf-8-sig"), content_type="text/csv")
        resp = self.client.post(
            self.URL + "import-preview/", {"file": upload},
            format="multipart")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["valid"], 2)

    def test_preview_and_create_accept_an_excel_upload(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "c.xlsx", _xlsx_bytes([
                ["email", "name"], ["a@example.com", "Rina"],
                ["b@example.com", "Sam"]]),
            content_type="application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet")
        resp = self.client.post(
            self.URL, {"name": "From file", "file": upload,
                       "consent_confirmed": "true"}, format="multipart")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["contact_count"], 2)

    def test_append_and_append_preview(self):
        pk = self._create().data["id"]
        preview = self.client.post(
            f"{self.URL}{pk}/import-preview/",
            {"text": "a@example.com\nc@example.com\n"}, format="json")
        self.assertEqual(preview.data["already_in_list"], 1)
        self.assertEqual(preview.data["to_add"], 1)
        appended = self.client.post(
            f"{self.URL}{pk}/import/",
            {"text": "a@example.com\nc@example.com\n",
             "consent_confirmed": True}, format="json")
        self.assertEqual(appended.status_code, 200, appended.data)
        self.assertEqual(appended.data["to_add"], 1)

    def test_contacts_action_lists_and_searches(self):
        pk = self._create().data["id"]
        resp = self.client.get(f"{self.URL}{pk}/contacts/")
        self.assertEqual(resp.data["count"], 2)
        resp = self.client.get(f"{self.URL}{pk}/contacts/?search=rina")
        self.assertEqual(
            [r["email"] for r in resp.data["results"]], ["a@example.com"])

    def test_delete_removes_the_list(self):
        pk = self._create().data["id"]
        self.assertEqual(
            self.client.delete(f"{self.URL}{pk}/").status_code, 204)
        self.assertEqual(self.client.get(self.URL).data["count"], 0)

    def test_the_name_is_unique_ignoring_case(self):
        self.assertEqual(self._create().status_code, 201)
        self.assertEqual(self._create(name="EVENT").status_code, 400)

    def test_search(self):
        self._create(name="Eid")
        self._create(name="Sale", text="z@example.com\n")
        resp = self.client.get(self.URL + "?search=eid")
        self.assertEqual([r["name"] for r in resp.data["results"]], ["Eid"])

    def test_append_needs_change_permission(self):
        pk = self._create().data["id"]
        viewer = self._user("ectc-view", ["view"])
        from rest_framework.test import APIClient
        client = APIClient()
        client.force_authenticate(user=viewer)
        resp = client.post(
            f"{self.URL}{pk}/import/",
            {"text": "x@example.com\n", "consent_confirmed": True},
            format="json")
        self.assertEqual(resp.status_code, 403)


class EmailContactListSummaryTest(TestCase):
    """GET .../email-contact-lists/summary/, mirroring the SMS one."""

    URL = "/api/v1/email-contact-lists/summary/"

    def setUp(self):
        from rest_framework.test import APIClient
        from user_api.models import User
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="ectc-sum", email="ectc-sum@example.com",
            password="TestPass123!", role="STAFF")
        self.client.force_authenticate(user=self.staff)

    def _grant(self, *codenames):
        from django.contrib.auth.models import Permission
        from user_api.models import User
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api", codename__in=codenames))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)

    def test_counts_active_lists_and_their_addresses(self):
        self._grant("view_emailcontactlist")
        make_email_contact_list(
            "One", [("a@example.com", "A"), ("b@example.com", "B")])
        make_email_contact_list("Two", [("a@example.com", "A")])
        make_email_contact_list(
            "Deleted", [("c@example.com", "C")], active=False)
        response = self.client.get(self.URL)
        self.assertEqual(response.data, {"lists": 2, "contacts": 3})


# ── Email log admin endpoints ──────────────────────


class EmailServiceCampaignBypassTest(TestCase):
    """EmailType.CAMPAIGN/TEST bypass EMAIL_TEMPLATE_REGISTRY."""

    def test_create_log_requires_subject_and_html_body(self):
        from email_api.constants import EmailType
        with self.assertRaises(Exception):
            EmailService.create_log(
                email_type=EmailType.CAMPAIGN, recipient="a@example.com")

    def test_create_log_stores_the_body_on_metadata(self):
        from email_api.constants import EmailType
        email_log = EmailService.create_log(
            email_type=EmailType.CAMPAIGN, recipient="a@example.com",
            subject="Sale!", html_body="<p>Hi</p>", text_body="Hi")
        self.assertEqual(email_log.subject, "Sale!")
        self.assertEqual(email_log.metadata["html_body"], "<p>Hi</p>")
        self.assertEqual(email_log.metadata["text_body"], "Hi")

    def test_send_uses_the_stored_body_not_a_template(self):
        from email_api.constants import EmailType
        email_log = EmailService.create_log(
            email_type=EmailType.TEST, recipient="a@example.com",
            subject="Test", html_body="<p>Hello</p>", text_body="Hello")
        with mock.patch(
                "email_api.services.email.EmailMultiAlternatives"
        ) as cls:
            instance = cls.return_value
            instance.message.return_value.get.return_value = "id"
            EmailService.send(email_log)
        self.assertEqual(cls.call_args.kwargs["body"], "Hello")
        instance.attach_alternative.assert_called_once_with(
            "<p>Hello</p>", "text/html")

    def test_a_transactional_type_is_unaffected(self):
        # WELCOME still resolves through the registry, as before.
        email_log = EmailService.create_log(
            email_type=EmailType.WELCOME, recipient="a@example.com")
        self.assertEqual(email_log.subject, "Welcome to Best Computer Hub")
        self.assertEqual(email_log.metadata, {})

    def test_campaign_send_carries_the_unsubscribe_header(self):
        from email_api.constants import EmailType
        email_log = EmailService.create_log(
            email_type=EmailType.CAMPAIGN, recipient="a@example.com",
            subject="Sale!", html_body="<p>Hi</p>", text_body="Hi",
            metadata={
                "unsubscribe_one_click_url":
                    "https://api.example.test/api/v1/email/unsubscribe/"
                    "?token=abc"})
        with mock.patch(
                "email_api.services.email.EmailMultiAlternatives") as cls:
            instance = cls.return_value
            instance.message.return_value.get.return_value = "id"
            EmailService.send(email_log)
        headers = cls.call_args.kwargs["headers"]
        self.assertEqual(
            headers["List-Unsubscribe"],
            "<https://api.example.test/api/v1/email/unsubscribe/"
            "?token=abc>")
        self.assertEqual(
            headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")

    def test_campaign_send_has_no_header_without_a_one_click_url(self):
        from email_api.constants import EmailType
        email_log = EmailService.create_log(
            email_type=EmailType.CAMPAIGN, recipient="a@example.com",
            subject="Sale!", html_body="<p>Hi</p>", text_body="Hi")
        with mock.patch(
                "email_api.services.email.EmailMultiAlternatives") as cls:
            instance = cls.return_value
            instance.message.return_value.get.return_value = "id"
            EmailService.send(email_log)
        self.assertIsNone(cls.call_args.kwargs["headers"])


class EmailLogApiTest(TestCase):
    """/api/v1/email-logs/, mirroring SmsLogViewSet."""

    URL = "/api/v1/email-logs/"

    def setUp(self):
        from rest_framework.test import APIClient
        from user_api.models import User
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="elog-staff", email="elog-staff@example.com",
            password="TestPass123!", role="STAFF")
        self.client.force_authenticate(user=self.staff)

    def _grant(self, *codenames):
        from django.contrib.auth.models import Permission
        from user_api.models import User
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api", codename__in=codenames))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)

    def _log(self, status_value):
        return EmailLog.objects.create(
            email_type=EmailType.TEST, status=status_value,
            recipient="a@example.com", sender="shop@example.com",
            subject="Test")

    def test_list_needs_view_permission(self):
        self._log(EmailStatus.SENT)
        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self._grant("view_emaillog")
        self.assertEqual(self.client.get(self.URL).status_code, 200)

    def test_status_filter_takes_several_statuses(self):
        self._grant("view_emaillog")
        sent = self._log(EmailStatus.SENT)
        failed = self._log(EmailStatus.FAILED)
        self._log(EmailStatus.PENDING)
        resp = self.client.get(
            f"{self.URL}?status={EmailStatus.SENT},{EmailStatus.FAILED}")
        self.assertEqual(
            {row["id"] for row in resp.data["results"]},
            {sent.id, failed.id})

    def test_status_filter_rejects_an_unknown_status(self):
        self._grant("view_emaillog")
        for value in ("99", "3,99", "abc"):
            resp = self.client.get(f"{self.URL}?status={value}")
            self.assertEqual(resp.status_code, 400, value)

    def test_send_test_needs_its_permission(self):
        resp = self.client.post(
            f"{self.URL}send-test/", {"recipient": "a@example.com"},
            format="json")
        self.assertEqual(resp.status_code, 403)

    def test_send_test_queues_one_email_after_commit(self):
        self._grant("send_test_email")
        with mock.patch(DELAY) as delay, \
                self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                f"{self.URL}send-test/", {"recipient": "a@example.com"},
                format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        log = EmailLog.objects.get()
        self.assertEqual(log.recipient, "a@example.com")
        self.assertEqual(log.email_type, EmailType.TEST)
        self.assertTrue(log.subject)
        delay.assert_called_once()

    def test_send_test_rejects_a_blank_recipient(self):
        self._grant("send_test_email")
        resp = self.client.post(
            f"{self.URL}send-test/", {"recipient": "not-an-email"},
            format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(EmailLog.objects.exists())


class EmailLogSummaryTest(TestCase):
    """GET .../email-logs/summary/, mirroring the SMS one."""

    URL = "/api/v1/email-logs/summary/"

    def setUp(self):
        from rest_framework.test import APIClient
        from user_api.models import User
        self.client = APIClient()
        self.staff = User.objects.create_user(
            username="elog-sum", email="elog-sum@example.com",
            password="TestPass123!", role="STAFF")
        self.client.force_authenticate(user=self.staff)

    def _grant(self, *codenames):
        from django.contrib.auth.models import Permission
        from user_api.models import User
        self.staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api", codename__in=codenames))
        self.staff = User.objects.get(pk=self.staff.pk)
        self.client.force_authenticate(user=self.staff)

    def _log(self, status_value):
        return EmailLog.objects.create(
            email_type=EmailType.TEST, status=status_value,
            recipient="a@example.com", sender="shop@example.com",
            subject="Test")

    def test_needs_its_view_permission(self):
        self.assertEqual(self.client.get(self.URL).status_code, 403)
        self._grant("view_emaillog")
        self.assertEqual(self.client.get(self.URL).status_code, 200)

    def test_counts_by_status_and_failure_rate(self):
        self._grant("view_emaillog")
        for value in (EmailStatus.SENT,) * 3 + (EmailStatus.FAILED,):
            self._log(value)
        self._log(EmailStatus.PENDING)
        self._log(EmailStatus.PROCESSING)
        data = self.client.get(self.URL).data
        self.assertEqual(data["total"], 6)
        self.assertEqual(data["sent"], 3)
        self.assertEqual(data["failed"], 1)
        self.assertEqual(data["in_progress"], 2)
        self.assertEqual(data["failure_rate"], 25.0)
        self.assertEqual(data["period"], "7d")

    def test_failure_rate_is_null_until_something_finished(self):
        self._grant("view_emaillog")
        self._log(EmailStatus.PENDING)
        self.assertIsNone(self.client.get(self.URL).data["failure_rate"])

    def test_period_rejects_an_unknown_value(self):
        self._grant("view_emaillog")
        resp = self.client.get(self.URL + "?period=nope")
        self.assertEqual(resp.status_code, 400)


# ── Email campaigns ──────────────────────

CAMPAIGN_DELAY = "email_api.tasks.dispatch_email_campaigns_task.delay"


def make_email_customer(n, email="", active=True, opt_out=False,
                         first_name="Cust"):
    """A customer account (+ profile) for campaign tests. `email=""`
    makes a real account with no email, same as SMS's `phone=""`."""
    from customer_api.models import CustomerProfile
    from user_api.models import User
    user = User.objects.create_user(
        username=f"ecamp{n}", email=email or f"placeholder{n}@example.com",
        password="TestPass123!", role="CUSTOMER", first_name=first_name,
        last_name=str(n), is_active=active)
    if not email:
        User.objects.filter(pk=user.pk).update(email="")
        user.refresh_from_db()
    return CustomerProfile.objects.create(
        user=user, customer_type="WEBSITE",
        is_active=active, sms_marketing_opt_out=opt_out)


@override_settings(
    EMAIL_CAMPAIGN_BATCH_SIZE=2, EMAIL_CAMPAIGN_BATCH_INTERVAL=60)
class EmailCampaignServiceTest(TestCase):
    """Audience, batch sending, schedule and cancel, mirroring SMS."""

    def setUp(self):
        from user_api.models import User
        self.staff = User.objects.create_user(
            username="ecamp-staff", email="ecamp-staff@example.com",
            password="TestPass123!", role="STAFF", first_name="Sam")
        patcher = mock.patch(DELAY)
        self.delay = patcher.start()
        self.addCleanup(patcher.stop)
        kick = mock.patch(CAMPAIGN_DELAY)
        kick.start()
        self.addCleanup(kick.stop)

    def campaign(self, subject="Hi {first_name}!", body="Hi {first_name}!",
                 **kwargs):
        from email_api.models import EmailCampaign
        return EmailCampaign.objects.create(
            name="Sale", subject=subject, body=body,
            created_by=self.staff, **kwargs)

    def audience(self, campaign):
        from collections import Counter
        from email_api.services import campaign as svc
        skipped = Counter()
        rows = [
            (e.user.pk if e.user else None, e.email)
            for e in svc.iter_audience(campaign, skipped)]
        return rows, dict(skipped)

    def test_audience_rules(self):
        a = make_email_customer(1, "a@example.com")
        make_email_customer(2, "")                       # no email
        make_email_customer(3, "c@example.com", active=False)
        make_email_customer(4, "d@example.com", opt_out=True)
        rows, skipped = self.audience(self.campaign())
        self.assertEqual(rows, [(a.user_id, "a@example.com")])
        self.assertEqual(skipped, {"NO_EMAIL": 1, "OPTED_OUT": 1})

    def test_the_same_address_in_two_accounts_gets_one_email(self):
        from django.contrib.auth.models import Permission  # noqa: F401
        first = make_email_customer(1, "dup@example.com")
        # A second account cannot share the unique User.email in this
        # codebase, so duplication here comes from a contact list
        # mirroring a customer's own address instead.
        from email_api.models import EmailContactList
        from email_api.tests import make_email_contact_list
        contact_list = make_email_contact_list(
            "Dup", [("dup@example.com", "Someone")], user=self.staff)
        campaign = self.campaign()
        campaign.contact_lists.add(contact_list)
        rows, skipped = self.audience(campaign)
        self.assertEqual(rows, [(first.user_id, "dup@example.com")])
        self.assertEqual(skipped, {"DUPLICATE": 1})
        self.assertTrue(EmailContactList.objects.filter(
            pk=contact_list.pk).exists())

    def test_selected_audience_accounts_for_everyone_chosen(self):
        from email_api.constants import AudienceType
        chosen = make_email_customer(1, "chosen@example.com")
        gone = make_email_customer(2, "gone@example.com", active=False)
        make_email_customer(3, "other@example.com")
        campaign = self.campaign(audience_type=AudienceType.SELECTED)
        campaign.customers.set([chosen, gone])
        rows, skipped = self.audience(campaign)
        self.assertEqual(rows, [(chosen.user_id, "chosen@example.com")])
        self.assertEqual(skipped, {"INACTIVE": 1})

    def test_preview_counts_recipients_and_samples(self):
        from email_api.services import campaign as svc
        make_email_customer(1, "one@example.com")
        make_email_customer(2, "two@example.com")
        campaign = self.campaign(body="Hi {first_name} — {store}")
        result = svc.preview_campaign(campaign)
        self.assertEqual(result["recipients"], 2)
        self.assertEqual(len(result["samples"]), 2)

    def test_start_snapshots_the_audience_but_creates_no_message(self):
        from email_api.constants import CampaignStatus
        from email_api.models import EmailCampaignRecipient, EmailLog
        from email_api.services import campaign as svc
        for n in range(1, 4):
            make_email_customer(n, f"c{n}@example.com")
        campaign = self.campaign()
        started, _ = svc.start_campaign(campaign.pk, self.staff)
        self.assertEqual(started.status, CampaignStatus.SENDING)
        self.assertEqual(started.total_recipients, 3)
        self.assertEqual(
            EmailCampaignRecipient.objects.filter(
                campaign=campaign).count(), 3)
        self.assertEqual(EmailLog.objects.count(), 0)
        self.delay.assert_not_called()

    def test_sending_goes_batch_by_batch_and_never_twice(self):
        from email_api.constants import CampaignStatus, EmailType
        from email_api.models import EmailLog
        from email_api.services import campaign as svc
        for n in range(1, 6):
            make_email_customer(n, f"c{n}@example.com")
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
        emails = list(EmailLog.objects.values_list("recipient", flat=True))
        self.assertEqual(len(emails), 5)
        self.assertEqual(len(set(emails)), 5)
        self.assertEqual(self.delay.call_count, 5)
        log = EmailLog.objects.get(recipient="c1@example.com")
        self.assertEqual(log.email_type, EmailType.CAMPAIGN)
        self.assertEqual(log.campaign_id, campaign.pk)
        self.assertIn("Hi Cust!", log.metadata["html_body"])
        self.assertIn(
            "unsubscribe", log.metadata["html_body"].lower())

    def test_a_restart_resumes_where_it_stopped(self):
        from email_api.models import EmailLog
        from email_api.services import campaign as svc
        for n in range(1, 4):
            make_email_customer(n, f"c{n}@example.com")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0 + timedelta(seconds=61))
        self.assertEqual(EmailLog.objects.count(), 3)
        self.assertEqual(
            len(set(EmailLog.objects.values_list(
                "recipient", flat=True))), 3)

    def test_an_opt_out_after_the_start_is_honoured_at_send_time(self):
        from customer_api.models import CustomerProfile
        from email_api.constants import RecipientStatus
        from email_api.models import EmailCampaignRecipient
        from email_api.services import campaign as svc
        kept = make_email_customer(1, "keep@example.com")
        changed = make_email_customer(2, "change@example.com")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        CustomerProfile.objects.filter(pk=changed.pk).update(
            sms_marketing_opt_out=True)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        recipients = {
            r.email: r.status
            for r in EmailCampaignRecipient.objects.filter(
                campaign=campaign)}
        self.assertEqual(
            recipients["keep@example.com"], RecipientStatus.DISPATCHED)
        self.assertEqual(
            recipients["change@example.com"], RecipientStatus.SKIPPED)
        self.assertEqual(kept.pk, kept.pk)  # silence unused warnings

    def test_cancel_stops_pending_recipients_and_unsent_logs(self):
        from email_api.constants import (
            CampaignStatus, EmailStatus, RecipientStatus,
        )
        from email_api.models import EmailCampaignRecipient, EmailLog
        from email_api.services import campaign as svc
        for n in range(1, 4):
            make_email_customer(n, f"c{n}@example.com")
        campaign = self.campaign()
        t0 = timezone.now()
        svc.start_campaign(campaign.pk, self.staff, now=t0)
        with self.captureOnCommitCallbacks(execute=True):
            svc.run_campaign_dispatch(now=t0)
        unsent = EmailLog.objects.filter(campaign=campaign).first()
        svc.cancel_campaign(campaign.pk, self.staff, now=t0)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, CampaignStatus.CANCELLED)
        unsent.refresh_from_db()
        self.assertEqual(unsent.status, EmailStatus.FAILED)
        self.assertEqual(
            EmailCampaignRecipient.objects.filter(
                campaign=campaign, status=RecipientStatus.PENDING).count(),
            0)

    def test_send_test_emails_the_campaign_text_to_one_address(self):
        from email_api.constants import EmailType
        from email_api.services import campaign as svc
        campaign = self.campaign(body="Hi {first_name}!")
        with mock.patch(DELAY), self.captureOnCommitCallbacks(execute=True):
            log = svc.send_test(campaign, "tester@example.com", self.staff)
        self.assertEqual(log.recipient, "tester@example.com")
        self.assertEqual(log.email_type, EmailType.CAMPAIGN)
        self.assertEqual(log.metadata["campaign_id"], campaign.pk)
        self.assertTrue(log.metadata["test"])

    def test_a_campaign_in_use_blocks_deleting_its_contact_list(self):
        from email_api.services.contacts import delete_contact_list
        from email_api.tests import make_email_contact_list
        contact_list = make_email_contact_list(
            "Blocked", [("x@example.com", "X")], user=self.staff)
        campaign = self.campaign()
        campaign.contact_lists.add(contact_list)
        with self.assertRaises(Exception):
            delete_contact_list(contact_list, self.staff)
        contact_list.refresh_from_db()
        self.assertTrue(contact_list.is_active)


class EmailCampaignApiTest(TestCase):
    """/api/v1/email-campaigns/, mirroring SmsCampaignViewSet."""

    URL = "/api/v1/email-campaigns/"

    def setUp(self):
        from rest_framework.test import APIClient
        for target in (DELAY, CAMPAIGN_DELAY):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.staff = self._user(
            "ecamp-api", ["view", "add", "change"], send=True)
        self.client = APIClient()
        self.client.force_authenticate(user=self.staff)

    def _user(self, username, actions, send=False):
        from django.contrib.auth.models import Permission
        from user_api.models import User
        user = User.objects.create_user(
            username=username, email=f"{username}@example.com",
            password="TestPass123!", role="STAFF", first_name="Sam")
        codes = [f"{a}_emailcampaign" for a in actions]
        if send:
            codes.append("send_email_campaign")
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="email_api", codename__in=codes))
        return user

    def _create(self, **extra):
        payload = {"name": "Sale", "subject": "Sale!", "body": "Hi!"}
        payload.update(extra)
        return self.client.post(self.URL, payload, format="json")

    def test_create_needs_its_add_permission(self):
        anon = self._user("ecamp-none", [])
        self.client.force_authenticate(user=anon)
        self.assertEqual(self._create().status_code, 403)

    def test_create_from_a_template_copies_its_text(self):
        from email_api.models import EmailTemplate
        template = EmailTemplate.objects.create(
            name="Eid", subject="Eid Mubarak", body="Eid Mubarak {first_name}")
        resp = self.client.post(
            self.URL, {"name": "Eid 2026", "template": template.pk},
            format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["subject"], "Eid Mubarak")
        self.assertEqual(resp.data["status"], "DRAFT")
        self.assertEqual(resp.data["created_by"], self.staff.id)

    def test_only_a_draft_or_scheduled_campaign_can_be_edited(self):
        from email_api.models import EmailCampaign
        pk = self._create().data["id"]
        EmailCampaign.objects.filter(pk=pk).update(status="SENDING")
        locked = self.client.patch(
            f"{self.URL}{pk}/", {"subject": "Late"}, format="json")
        self.assertEqual(locked.status_code, 400)

    def test_send_now_requires_send_permission(self):
        make_email_customer(1, "one@example.com")
        viewer = self._user("ecamp-view", ["view", "add", "change"])
        self.client.force_authenticate(user=viewer)
        pk = self._create().data["id"]
        resp = self.client.post(f"{self.URL}{pk}/send/", {}, format="json")
        self.assertEqual(resp.status_code, 403)

    def test_send_now_starts_the_campaign(self):
        make_email_customer(1, "one@example.com")
        pk = self._create().data["id"]
        resp = self.client.post(f"{self.URL}{pk}/send/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["status"], "SENDING")
        self.assertEqual(resp.data["total_recipients"], 1)

    def test_cancel_stops_a_sending_campaign(self):
        make_email_customer(1, "one@example.com")
        pk = self._create().data["id"]
        self.client.post(f"{self.URL}{pk}/send/", {}, format="json")
        resp = self.client.post(f"{self.URL}{pk}/cancel/", {}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["status"], "CANCELLED")

    def test_preview_does_not_send_anything(self):
        from email_api.models import EmailLog
        make_email_customer(1, "one@example.com")
        pk = self._create().data["id"]
        resp = self.client.get(f"{self.URL}{pk}/preview/")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["recipients"], 1)
        self.assertEqual(EmailLog.objects.count(), 0)

    def test_test_send_queues_one_email(self):
        pk = self._create().data["id"]
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                f"{self.URL}{pk}/test-send/",
                {"email": "tester@example.com"}, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["recipient"], "tester@example.com")

    def test_summary_needs_its_view_permission(self):
        viewer = self._user("ecamp-sum", [])
        self.client.force_authenticate(user=viewer)
        self.assertEqual(
            self.client.get(f"{self.URL}summary/").status_code, 403)


class EmailUnsubscribeViewTest(TestCase):
    """GET/POST /api/v1/email/unsubscribe/, public and unauthenticated."""

    URL = "/api/v1/email/unsubscribe/"

    def setUp(self):
        from rest_framework.test import APIClient
        self.client = APIClient()

    def test_get_returns_the_token_s_address(self):
        from email_api.services.unsubscribe import generate_token
        token = generate_token("person@example.com")
        resp = self.client.get(self.URL, {"token": token})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["email"], "person@example.com")

    def test_get_rejects_an_invalid_token(self):
        resp = self.client.get(self.URL, {"token": "not-a-real-token"})
        self.assertEqual(resp.status_code, 400)

    def test_an_old_token_still_works(self):
        # Issue #792: an old email's unsubscribe link never expires.
        import time

        from email_api.services import unsubscribe as svc
        token = svc.generate_token("person@example.com")
        two_years = time.time() + 2 * 365 * 24 * 3600
        with mock.patch("django.core.signing.time.time",
                        return_value=two_years):
            resp = self.client.get(self.URL, {"token": token})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["email"], "person@example.com")

    def test_post_opts_out_a_matching_customer(self):
        from email_api.services.unsubscribe import generate_token
        profile = make_email_customer(1, "cust@example.com")
        token = generate_token("cust@example.com")
        resp = self.client.post(self.URL, {"token": token}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data["unsubscribed"])
        profile.refresh_from_db()
        self.assertTrue(profile.sms_marketing_opt_out)

    def test_post_blocks_a_non_customer_address(self):
        from email_api.models import EmailDoNotMessage
        from email_api.services.unsubscribe import generate_token
        token = generate_token("nobody@example.com")
        resp = self.client.post(self.URL, {"token": token}, format="json")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(EmailDoNotMessage.objects.filter(
            email="nobody@example.com").exists())

    def test_post_is_idempotent(self):
        from email_api.services.unsubscribe import generate_token
        token = generate_token("twice@example.com")
        self.client.post(self.URL, {"token": token}, format="json")
        resp = self.client.post(self.URL, {"token": token}, format="json")
        self.assertEqual(resp.status_code, 200)

    def test_post_rejects_an_invalid_token(self):
        resp = self.client.post(
            self.URL, {"token": "garbage"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_get_never_changes_anything(self):
        from email_api.models import EmailDoNotMessage
        from email_api.services.unsubscribe import generate_token
        token = generate_token("readonly@example.com")
        self.client.get(self.URL, {"token": token})
        self.assertFalse(EmailDoNotMessage.objects.exists())

    def test_one_click_url_uses_api_base_url_and_reverse(self):
        from email_api.services.unsubscribe import unsubscribe_links
        with override_settings(
                API_BASE_URL="https://api.example.test"):
            human_url, one_click_url = unsubscribe_links("a@example.com")
        self.assertTrue(one_click_url.startswith(
            "https://api.example.test/api/v1/email/unsubscribe/?token="))
        # Both links carry the same token.
        token = one_click_url.split("token=")[1]
        self.assertTrue(human_url.endswith(f"token={token}"))

    def test_one_click_url_is_empty_without_api_base_url(self):
        from email_api.services.unsubscribe import unsubscribe_links
        with override_settings(API_BASE_URL=""):
            _, one_click_url = unsubscribe_links("a@example.com")
        self.assertEqual(one_click_url, "")

    def test_a_mail_client_can_post_form_encoded_with_no_body(self):
        from customer_api.models import CustomerProfile
        from email_api.services.unsubscribe import generate_token
        profile = make_email_customer(1, "oneclick@example.com")
        token = generate_token("oneclick@example.com")
        resp = self.client.post(
            f"{self.URL}?token={token}",
            data="List-Unsubscribe=One-Click",
            content_type="application/x-www-form-urlencoded")
        self.assertEqual(resp.status_code, 200, resp.data)
        profile.refresh_from_db()
        self.assertTrue(
            CustomerProfile.objects.get(
                pk=profile.pk).sms_marketing_opt_out)


@override_settings(
    FRONTEND_BASE_URL="https://shop.example",
    API_BASE_URL="https://api.example.test",
    EMAIL_CAMPAIGN_BATCH_SIZE=10, EMAIL_CAMPAIGN_BATCH_INTERVAL=60)
class EmailCampaignSafetyTest(TestCase):
    """Escaping and unsubscribe configuration (issue #792)."""

    def setUp(self):
        from user_api.models import User
        self.staff = User.objects.create_user(
            username="safe-staff", email="safe-staff@example.com",
            password="TestPass123!", role="STAFF", first_name="Sam")
        for target in (DELAY, CAMPAIGN_DELAY):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def campaign(self, **kwargs):
        from email_api.models import EmailCampaign
        fields = dict(
            name="Sale", subject="Hi {first_name}",
            body="<p>Hello {full_name}</p>", created_by=self.staff)
        fields.update(kwargs)
        return EmailCampaign.objects.create(**fields)

    def test_names_are_escaped_in_the_html_and_read_normally_in_text(self):
        from email_api.models import EmailLog
        from email_api.services import campaign as svc
        profile = make_email_customer(
            1, "esc@example.com", first_name="<b>Eve</b>")
        campaign = self.campaign()
        svc.start_campaign(campaign.pk, self.staff)
        svc.run_campaign_dispatch()
        log = EmailLog.objects.get(recipient="esc@example.com")
        self.assertIn("&lt;b&gt;Eve&lt;/b&gt;", log.metadata["html_body"])
        self.assertNotIn("<b>Eve", log.metadata["html_body"])
        self.assertIn("<b>Eve</b>", log.metadata["text_body"])
        self.assertTrue(profile.pk)

    def test_the_subject_is_one_line(self):
        from email_api.models import EmailLog
        from email_api.services import campaign as svc
        make_email_customer(2, "line@example.com", first_name="A\nB")
        svc.start_campaign(self.campaign().pk, self.staff)
        svc.run_campaign_dispatch()
        log = EmailLog.objects.get(recipient="line@example.com")
        self.assertNotIn("\n", log.subject)
        self.assertEqual(log.subject, "Hi A B")

    def test_sending_needs_the_store_address(self):
        from rest_framework.exceptions import ValidationError
        from email_api.services import campaign as svc
        make_email_customer(3, "cfg@example.com")
        campaign = self.campaign()
        with override_settings(FRONTEND_BASE_URL=""):
            with self.assertRaises(ValidationError):
                svc.start_campaign(campaign.pk, self.staff)
            with self.assertRaises(ValidationError):
                svc.send_test(campaign, "me@example.com", self.staff)
            preview = svc.preview_campaign(campaign)
        self.assertTrue(any(
            "FRONTEND_BASE_URL" in w for w in preview["warnings"]))
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, "DRAFT")

    def test_a_missing_api_address_only_warns(self):
        from email_api.services import campaign as svc
        make_email_customer(4, "warn@example.com")
        with override_settings(API_BASE_URL=""):
            _, warnings = svc.start_campaign(
                self.campaign().pk, self.staff)
        self.assertTrue(any("API_BASE_URL" in w for w in warnings))


class EmailSendRetryTest(TestCase):
    """A message that may already be accepted is never sent again (#792)."""

    def make_log(self):
        from email_api.constants import EmailType
        return EmailService.create_log(
            email_type=EmailType.TEST, recipient="r@example.com",
            subject="S", html_body="<p>x</p>", text_body="x")

    def send_with(self, open_exc=None, send_exc=None, save_exc=None):
        from email_api.services.email import EmailDeliveryError
        log = self.make_log()
        connection = mock.Mock()
        connection.open.side_effect = open_exc
        with mock.patch(
                "email_api.services.email.get_connection",
                return_value=connection), mock.patch(
                "email_api.services.email.EmailMultiAlternatives"
        ) as cls:
            cls.return_value.send.side_effect = send_exc
            cls.return_value.message.return_value.get.return_value = "id"
            if save_exc:
                with mock.patch.object(
                        type(log), "save", side_effect=save_exc):
                    result = EmailService.send(log)
                return result, None
            try:
                return EmailService.send(log), None
            except EmailDeliveryError as exc:
                return None, exc

    def test_cannot_connect_is_retryable(self):
        _, exc = self.send_with(open_exc=ConnectionRefusedError("no"))
        self.assertTrue(exc.retryable)

    def test_a_timeout_after_connecting_is_not_retryable(self):
        import socket
        _, exc = self.send_with(send_exc=socket.timeout("slow"))
        self.assertFalse(exc.retryable)

    def test_a_disconnect_mid_send_is_not_retryable(self):
        import smtplib
        _, exc = self.send_with(
            send_exc=smtplib.SMTPServerDisconnected("gone"))
        self.assertFalse(exc.retryable)

    def test_a_temporary_refusal_is_retryable_a_permanent_one_is_not(self):
        import smtplib
        _, temp = self.send_with(
            send_exc=smtplib.SMTPDataError(451, b"try later"))
        self.assertTrue(temp.retryable)
        _, perm = self.send_with(
            send_exc=smtplib.SMTPDataError(554, b"rejected"))
        self.assertFalse(perm.retryable)

    def test_failing_to_record_a_sent_email_does_not_raise(self):
        result, exc = self.send_with(save_exc=RuntimeError("db down"))
        self.assertIsNone(exc)
        self.assertIsNotNone(result)

    def test_the_task_does_not_resend_when_not_retryable(self):
        import socket
        log = self.make_log()
        with mock.patch(
                "email_api.services.email.get_connection"
        ), mock.patch(
                "email_api.services.email.EmailMultiAlternatives"
        ) as cls:
            cls.return_value.send.side_effect = socket.timeout("slow")
            result = send_email_task.apply(args=(log.id, {}))
        log.refresh_from_db()
        self.assertEqual(cls.return_value.send.call_count, 1)
        from email_api.constants import EmailStatus
        self.assertEqual(log.status, EmailStatus.FAILED)
        self.assertIn("not resent", log.error_message)
        self.assertTrue(result.failed())


class OrderNotificationRecipientEmailCaseTest(TestCase):
    def _create(self, email, **kwargs):
        from email_api.models import OrderNotificationRecipient

        return OrderNotificationRecipient.objects.create(
            email=email, **kwargs
        )

    def test_save_stores_the_email_lowercase(self):
        recipient = self._create("  Warehouse@Example.com ")

        recipient.refresh_from_db()
        self.assertEqual(recipient.email, "warehouse@example.com")

    def test_database_rejects_a_case_variant_of_a_live_recipient(self):
        from django.core.exceptions import ValidationError
        from django.db import IntegrityError, transaction
        from email_api.models import OrderNotificationRecipient

        self._create("warehouse@example.com")
        duplicate = OrderNotificationRecipient(email="Warehouse@example.com")

        with self.assertRaises(ValidationError):
            duplicate.full_clean()
        # A bulk insert skips save(), so the constraint itself must hold.
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderNotificationRecipient.objects.bulk_create([
                OrderNotificationRecipient(email="WAREHOUSE@example.com")
            ])

    def test_a_deleted_recipient_does_not_block_the_address(self):
        from django.utils import timezone as tz

        self._create("warehouse@example.com", deleted_at=tz.now())

        self._create("Warehouse@example.com")

    def test_collecting_recipients_drops_case_variant_duplicates(self):
        from email_api.services.order_notification import (
            get_active_order_notification_emails,
        )

        # The constraint now blocks such rows, so feed the safety net the
        # rows an older database could still hold.
        rows = [(1, "Ops@Example.com"), (2, "ops@example.com"),
                (3, "other@example.com")]
        with mock.patch(
            "email_api.services.order_notification"
            ".OrderNotificationRecipient.objects"
        ) as manager:
            manager.filter.return_value.order_by.return_value \
                .values_list.return_value = rows
            result = get_active_order_notification_emails()

        self.assertEqual(
            result, [(1, "ops@example.com"), (3, "other@example.com")]
        )


class OrderNotificationRecipientMigrationTest(TransactionTestCase):
    migrate_from = [("email_api", "0013_emailcampaign_emaillog_campaign_and_more")]
    migrate_to = [("email_api", "0014_order_notification_recipient_email_ci")]

    def _migrate(self, targets):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        from django.core.management import call_command

        call_command("migrate", verbosity=0)

    def test_case_variants_are_merged_and_emails_lowercased(self):
        old_apps = self._migrate(self.migrate_from)
        Recipient = old_apps.get_model(
            "email_api", "OrderNotificationRecipient"
        )
        paused = Recipient.objects.create(
            email="Ops@example.com", is_active=False
        )
        active = Recipient.objects.create(email="ops@example.com")
        later = Recipient.objects.create(email="OPS@example.com")
        mixed = Recipient.objects.create(email="Mixed@Example.com")

        with mock.patch("builtins.print"):
            new_apps = self._migrate(self.migrate_to)
        Recipient = new_apps.get_model(
            "email_api", "OrderNotificationRecipient"
        )

        live = Recipient.objects.filter(deleted_at__isnull=True)
        self.assertEqual(
            sorted(live.values_list("pk", "email")),
            sorted([(active.pk, "ops@example.com"),
                    (mixed.pk, "mixed@example.com")]),
        )
        self.assertTrue(
            Recipient.objects.get(pk=paused.pk).deleted_at is not None
        )
        self.assertTrue(
            Recipient.objects.get(pk=later.pk).deleted_at is not None
        )


class OrderConfirmationInvoiceAttachmentTest(EmailTestBase):
    """The confirmation email carries the order's invoice PDF (#929)."""

    def setUp(self):
        from datetime import date

        from customer_api.models import CustomerProfile
        from product_api.models import Product, ProductVariant
        from sale_api.models import (
            PaymentMethod, Sale, SaleItem, SaleStatus,
        )
        from user_api.models import User

        user = User.objects.create_user(
            username="mail-cust", email="mail-cust@example.com",
            password="test-pass-123", role="CUSTOMER",
        )
        customer = CustomerProfile.objects.create(user=user)
        method = PaymentMethod.objects.get_or_create(
            code="COD", defaults={"name": "Cash on Delivery"},
        )[0]
        self.sale = Sale.objects.create(
            customer=customer, payment_method=method,
            sale_date=date(2026, 12, 20), status=SaleStatus.PENDING,
            subtotal_amount=Decimal("100.00"),
            total_amount=Decimal("100.00"),
            invoice_number="MAIL-INV-1",
        )
        variant = ProductVariant.objects.create(
            product=Product.objects.create(
                name="Mail Widget",
                current_selling_price=Decimal("100.00"),
            ),
            sku="MAIL-SKU",
        )
        SaleItem.objects.create(
            sale=self.sale, product_variant=variant, quantity=1,
            unit_price=Decimal("100.00"), line_total=Decimal("100.00"),
        )

    def _send(self, email_type=EmailType.ORDER_CONFIRMATION, **metadata):
        from django.core import mail

        email_log = self._log(metadata=metadata)
        email_log.email_type = email_type
        email_log.save(update_fields=["email_type"])
        EmailService.send(
            email_log, {"customer_name": "Karim", "invoice_number": "X"},
        )
        return email_log, mail.outbox[-1]

    @staticmethod
    def _pdfs(message):
        return [
            a for a in message.attachments
            if isinstance(a, tuple) and a[2] == "application/pdf"
        ]

    def test_confirmation_email_carries_one_invoice_pdf(self):
        email_log, message = self._send(sale_id=self.sale.id)
        pdfs = self._pdfs(message)
        self.assertEqual(len(pdfs), 1)
        self.assertEqual(pdfs[0][0], "MAIL-INV-1.pdf")
        self.assertTrue(pdfs[0][1].startswith(b"%PDF"))
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.SENT)

    def test_other_email_types_carry_no_pdf(self):
        _, message = self._send(
            email_type=EmailType.ORDER_PLACED_NOTIFICATION,
            sale_id=self.sale.id,
        )
        self.assertEqual(self._pdfs(message), [])

    def test_missing_sale_still_sends_the_email(self):
        email_log, message = self._send(sale_id=999999)
        self.assertEqual(self._pdfs(message), [])
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.SENT)

    def test_pdf_failure_still_sends_the_email(self):
        with mock.patch(
            "sale_api.invoice.build_invoice_pdf",
            side_effect=RuntimeError("boom"),
        ):
            email_log, message = self._send(sale_id=self.sale.id)
        self.assertEqual(self._pdfs(message), [])
        email_log.refresh_from_db()
        self.assertEqual(email_log.status, EmailStatus.SENT)

    def test_resend_builds_a_fresh_pdf_without_duplicating(self):
        from django.core import mail

        email_log, _ = self._send(sale_id=self.sale.id)
        before = len(mail.outbox)
        send_email_task.apply(args=(email_log.id, {}))
        self.assertEqual(len(mail.outbox), before)
