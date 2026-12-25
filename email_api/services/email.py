# email_api/services/email.py
import json
import logging
import smtplib
from datetime import timedelta
from pathlib import Path

from django.db import IntegrityError, transaction
from django.conf import settings
from django.core.mail import EmailMultiAlternatives, get_connection
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.template.loader import render_to_string
from django.utils import timezone
from email.mime.image import MIMEImage

from email_api.constants import (
    EMAIL_TEMPLATE_REGISTRY,
    EmailStatus,
    EmailType,
)
from email_api.models.email_log import EmailLog
from email_api.services.attachments import build_attachments
from meta_api.services import get_company_profile


logger = logging.getLogger(__name__)

# A log untouched for this long is no longer being worked on: the
# Celery retry countdown is 60 seconds and there are 3 retries.
STALE_EMAIL_AFTER = timedelta(minutes=15)
MAX_RECOVERY_ATTEMPTS = 3


class EmailDeliveryError(Exception):
    """
    Raised when email delivery fails.

    `retryable` is True only when the message was certainly not accepted
    by the SMTP server (it could not be reached, or it answered with a
    temporary 4xx refusal), so sending it again cannot deliver it twice.
    A timeout or disconnect after the connection was made is not
    retryable: the server may already have the message.
    """

    def __init__(self, message="", retryable=True):
        super().__init__(message)
        self.retryable = retryable


def _refused_before_acceptance(exc):
    """True if the SMTP server answered with a temporary (4xx) refusal,
    i.e. it did not accept the message."""
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [code for code, _ in exc.recipients.values()]
        return bool(codes) and all(400 <= code < 500 for code in codes)
    if isinstance(exc, smtplib.SMTPResponseException):
        return 400 <= exc.smtp_code < 500
    return False


class EmailService:

    @staticmethod
    def create_log(
        *,
        email_type,
        recipient,
        related_user=None,
        metadata=None,
        idempotency_key=None,
        subject=None,
        html_body=None,
        text_body=None,
    ):
        if not recipient:
            raise ValidationError("Email recipient is required.")

        if not email_type:
            raise ValidationError("Email type is required.")

        if email_type in (EmailType.CAMPAIGN, EmailType.TEST):
            # A campaign (or staff test) email's subject/body are
            # admin-authored text (an EmailTemplate, already
            # placeholder-rendered, or a typed test message), never a
            # static Django template file, so there is no registry entry
            # to look up — the body is carried on the log itself instead.
            if not subject or not html_body:
                raise ValidationError(
                    "subject and html_body are required for a campaign "
                    "or test email.")
            metadata = {
                **(metadata or {}),
                "html_body": html_body,
                "text_body": text_body or "",
            }
        else:
            template_config = EMAIL_TEMPLATE_REGISTRY.get(email_type)

            if not template_config:
                raise ValueError(
                    f"No email template configured for: {email_type}"
                )
            subject = subject or template_config["subject"]

        return EmailLog.objects.create(
            email_type=email_type,
            status=EmailStatus.PENDING,
            recipient=recipient,
            sender=settings.DEFAULT_FROM_EMAIL,
            subject=subject,
            provider="smtp",
            related_user=related_user,
            metadata=metadata or {},
            idempotency_key=idempotency_key,
        )

    @staticmethod
    def send(email_log, context=None):
        context = {
            "footer_company_name": get_company_profile().email_footer_name,
            **(context or {}),
        }

        if email_log.email_type in (EmailType.CAMPAIGN, EmailType.TEST):
            # Pre-rendered on the log at creation time (see create_log):
            # never a Django template, so admin-authored HTML is never
            # passed through Template() and cannot execute template tags.
            text_message = email_log.metadata.get("text_body") or ""
            html_message = email_log.metadata.get("html_body") or ""
        else:
            template_config = EMAIL_TEMPLATE_REGISTRY.get(
                email_log.email_type
            )

            if not template_config:
                raise ValueError(
                    f"No email template configured for: "
                    f"{email_log.email_type}"
                )

            text_message = render_to_string(
                template_config["text"],
                context,
            )

            html_message = render_to_string(
                template_config["html"],
                context,
            )

        headers = None
        if email_log.email_type == EmailType.CAMPAIGN:
            one_click_url = email_log.metadata.get(
                "unsubscribe_one_click_url")
            if one_click_url:
                # RFC 8058: a mail client may POST here directly, no
                # human in the loop, instead of opening the footer link.
                headers = {
                    "List-Unsubscribe": f"<{one_click_url}>",
                    "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                }

        try:
            connection = get_connection(fail_silently=False)
            email = EmailMultiAlternatives(
                subject=email_log.subject,
                body=text_message,
                from_email=email_log.sender,
                to=[email_log.recipient],
                connection=connection,
                headers=headers,
            )

            email.attach_alternative(
                html_message,
                "text/html",
            )

            logo_path = (
                Path(__file__).resolve().parent.parent
                / "static"
                / "email"
                / "round_logo_best_computer_hub.png"
            )

            with open(logo_path, "rb") as logo_file:
                logo = MIMEImage(
                    logo_file.read(),
                    _subtype="png",
                )

            logo.add_header(
                "Content-ID",
                "<bchl-logo>",
            )

            logo.add_header(
                "Content-Disposition",
                "inline",
                filename="round_logo_best_computer_hub.png",
            )

            email.attach(logo)

            for filename, content, mimetype in build_attachments(
                email_log
            ):
                email.attach(filename, content, mimetype)

            try:
                connection.open()
            except Exception as exc:
                # Never reached the server: safe to try again.
                raise EmailDeliveryError(str(exc), retryable=True) from exc
            try:
                email.send(
                    fail_silently=False,
                )
            except Exception as exc:
                raise EmailDeliveryError(
                    str(exc),
                    retryable=_refused_before_acceptance(exc),
                ) from exc
            finally:
                try:
                    connection.close()
                except Exception:
                    pass

            message_id = email.message().get("Message-ID")

        except EmailDeliveryError:
            raise
        except Exception as exc:
            # Building the message failed; nothing was sent, but trying
            # again cannot help either.
            raise EmailDeliveryError(str(exc), retryable=False) from exc

        # The server accepted the message. Whatever happens while
        # recording it, it must never be sent again.
        email_log.status = EmailStatus.SENT
        email_log.sent_at = timezone.now()
        email_log.provider_message_id = message_id or ""
        try:
            email_log.save(
                update_fields=[
                    "status",
                    "sent_at",
                    "provider_message_id",
                    "updated_at",
                ],
            )
        except Exception:
            logger.exception(
                "Email log %s was sent but could not be marked SENT.",
                email_log.pk)
        return email_log

    @staticmethod
    def queue(
        *,
        email_type,
        recipient,
        context=None,
        related_user=None,
        metadata=None,
        idempotency_key=None,
        persist_context=False,
        subject=None,
        html_body=None,
        text_body=None,
    ):
        """
        Create an EmailLog and send it through Celery after commit.

        ``persist_context`` stores the template context on the log
        so the email can be resent if dispatch is lost. Leave it
        off for emails whose context holds secrets (tokens, links).

        ``subject`` overrides the registry subject for this email.
        ``html_body``/``text_body`` are required instead, for
        ``EmailType.CAMPAIGN``, which has no registry entry.
        """
        if persist_context:
            context = json.loads(
                json.dumps(context or {}, cls=DjangoJSONEncoder)
            )
            metadata = {**(metadata or {}), "context": context}

        if idempotency_key:
            existing_log = EmailLog.objects.filter(
                idempotency_key=idempotency_key,
            ).first()

            if existing_log:
                return existing_log

        try:
            with transaction.atomic():
                email_log = EmailService.create_log(
                    email_type=email_type,
                    recipient=recipient,
                    related_user=related_user,
                    metadata=metadata,
                    idempotency_key=idempotency_key,
                    subject=subject,
                    html_body=html_body,
                    text_body=text_body,
                )
        except IntegrityError:
            if not idempotency_key:
                raise

            email_log = EmailLog.objects.get(
                idempotency_key=idempotency_key,
            )

        transaction.on_commit(
            lambda: dispatch_send_task(
                email_log.id,
                context or {},
            )
        )

        return email_log


def dispatch_send_task(email_log_id, context, raise_errors=True):
    """
    Hand an email to Celery.

    If the broker is unreachable the log stays PENDING with the
    reason recorded, so ``recover_stale_email_logs`` can retry it.
    """
    from email_api.tasks import send_email_task

    try:
        send_email_task.delay(email_log_id, context)
    except Exception as exc:
        logger.exception(
            "Could not dispatch email log %s.", email_log_id
        )
        EmailLog.objects.filter(
            pk=email_log_id,
            status=EmailStatus.PENDING,
        ).update(
            error_message=f"Dispatch failed: {exc}",
            updated_at=timezone.now(),
        )
        if raise_errors:
            raise


def _recover_pending_log(log_id, cutoff, max_attempts):
    """
    Re-dispatch one stale PENDING log, or fail it if it cannot be
    resent. Returns "redispatched", "failed" or None (skipped).
    """
    with transaction.atomic():
        email_log = (
            EmailLog.objects.select_for_update(skip_locked=True)
            .filter(
                pk=log_id,
                status=EmailStatus.PENDING,
                updated_at__lte=cutoff,
            )
            .first()
        )
        if email_log is None:
            return None

        context = email_log.metadata.get("context")
        attempts = email_log.metadata.get("recovery_attempts", 0)
        if context is None or attempts >= max_attempts:
            email_log.status = EmailStatus.FAILED
            email_log.error_message = (
                "Never sent and no stored context to resend it."
                if context is None
                else f"Not sent after {attempts} recovery attempts."
            )
            email_log.save(
                update_fields=["status", "error_message", "updated_at"]
            )
            return "failed"

        email_log.metadata = {
            **email_log.metadata,
            "recovery_attempts": attempts + 1,
        }
        email_log.save(update_fields=["metadata", "updated_at"])

    dispatch_send_task(log_id, context, raise_errors=False)
    return "redispatched"


def recover_stale_email_logs(
    stale_after=STALE_EMAIL_AFTER,
    batch_size=100,
    max_attempts=MAX_RECOVERY_ATTEMPTS,
):
    """
    Stop email logs from staying PENDING or PROCESSING forever.

    - PROCESSING for longer than ``stale_after``: the worker died
      or hung mid-send. The email may already have been delivered,
      so it is marked FAILED, never resent automatically.
    - PENDING for longer than ``stale_after``: it was never picked
      up (broker down, task lost). It is re-dispatched with its
      stored context, at most ``max_attempts`` times; without a
      stored context it is marked FAILED.

    The send task claims a log with a PENDING -> PROCESSING update,
    so a re-dispatched log is sent at most once.
    """
    now = timezone.now()
    cutoff = now - stale_after

    stuck_ids = list(
        EmailLog.objects.filter(
            status=EmailStatus.PROCESSING,
            updated_at__lte=cutoff,
        )
        .order_by("id")
        .values_list("id", flat=True)[:batch_size]
    )
    failed = EmailLog.objects.filter(
        id__in=stuck_ids,
        status=EmailStatus.PROCESSING,
    ).update(
        status=EmailStatus.FAILED,
        error_message=(
            "Stopped while processing; it may already have been "
            "sent, so it was not resent."
        ),
        updated_at=now,
    )

    redispatched = 0
    pending_ids = list(
        EmailLog.objects.filter(
            status=EmailStatus.PENDING,
            updated_at__lte=cutoff,
        )
        .order_by("id")
        .values_list("id", flat=True)[:batch_size]
    )
    for log_id in pending_ids:
        outcome = _recover_pending_log(log_id, cutoff, max_attempts)
        if outcome == "redispatched":
            redispatched += 1
        elif outcome == "failed":
            failed += 1

    return {"redispatched": redispatched, "failed": failed}
