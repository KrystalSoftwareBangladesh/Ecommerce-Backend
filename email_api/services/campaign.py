# email_api/services/campaign.py
"""
Bulk email campaigns, mirroring `sms_api.services.campaign`.

A campaign starts (now, or at its scheduled time) by taking a snapshot of
its audience as `EmailCampaignRecipient` rows. No message exists yet: the
Beat dispatcher (`run_campaign_dispatch`) turns the next
`EMAIL_CAMPAIGN_BATCH_SIZE` pending recipients into `EmailLog`s, waits
`EMAIL_CAMPAIGN_BATCH_INTERVAL` seconds and repeats. Because progress
lives in the database (`next_batch_at`, recipient status), it resumes by
itself after a restart and never sends an address twice.
"""
import logging
from collections import Counter, namedtuple
from datetime import timedelta
from html import unescape

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.html import strip_tags

from rest_framework.exceptions import ValidationError

from customer_api.models import CustomerProfile

from email_api.constants import (
    AudienceType,
    CampaignStatus,
    EmailStatus,
    EmailType,
    RecipientStatus,
    SkipReason,
)
from email_api.models import (
    EmailCampaign,
    EmailCampaignRecipient,
    EmailContact,
    EmailLog,
)
from email_api.services import templates
from email_api.services.contacts import canonical_email, do_not_email_addresses
from email_api.services.email import EmailService, dispatch_send_task
from email_api.services.unsubscribe import (
    one_click_warning,
    unsubscribe_configuration_problem,
    unsubscribe_footer_html,
    unsubscribe_footer_text,
    unsubscribe_links,
)

logger = logging.getLogger(__name__)

SNAPSHOT_CHUNK = 1000
MIN_SCHEDULE_LEAD = timedelta(minutes=1)
MAX_SUBJECT_PREVIEW_SAMPLES = 3


def plain_text(html_body):
    """The text part of an HTML body: tags removed, entities decoded (so
    an escaped name or `&amp;` reads normally)."""
    return unescape(strip_tags(html_body))


# --- addresses ----------------------------------------------------------

def opted_out_emails():
    """Every address of every customer who opted out of promotional
    email (the shared `sms_marketing_opt_out` flag)."""
    emails = set()
    for profile in CustomerProfile.objects.filter(
            sms_marketing_opt_out=True).select_related("user"):
        email = canonical_email(profile.user.email)
        if email:
            emails.add(email)
    return emails


# --- audience -------------------------------------------------------------

# One person to message. `user` is None for an imported contact.
AudienceEntry = namedtuple(
    "AudienceEntry",
    ["user", "email", "first_name", "full_name", "contact_list_id"])


def _profiles(campaign):
    profiles = CustomerProfile.objects.select_related("user").order_by("id")
    if campaign.audience_type == AudienceType.SELECTED:
        return profiles.filter(email_campaigns=campaign)
    if campaign.audience_type == AudienceType.NONE:
        return profiles.none()
    return profiles.filter(
        is_active=True, user__is_active=True, user__is_deleted=False)


def _split_name(name):
    """An imported contact's name as (first, full): first word, whole."""
    full = " ".join((name or "").split())
    return (full.split(" ")[0] if full else ""), full


def iter_audience(campaign, skipped):
    """
    Yield an `AudienceEntry` for everyone who may be messaged, one per
    distinct address, and count the others in `skipped` (a Counter keyed
    by `SkipReason`). Customers come first (the lowest customer id
    wins), then the imported contacts, so a customer always wins over a
    contact with the same address. An address whose customer opted out,
    or that is on the do-not-email list, is never included.
    """
    opted_out = opted_out_emails()
    blocked = do_not_email_addresses()
    seen = set()
    for profile in _profiles(campaign).iterator(chunk_size=500):
        user = profile.user
        if not (profile.is_active and user.is_active
                and not user.is_deleted):
            skipped[SkipReason.INACTIVE] += 1
            continue
        raw = user.email
        if not (raw or "").strip():
            skipped[SkipReason.NO_EMAIL] += 1
            continue
        email = canonical_email(raw)
        if not email:
            skipped[SkipReason.INVALID_EMAIL] += 1
            continue
        if profile.sms_marketing_opt_out or email in opted_out:
            skipped[SkipReason.OPTED_OUT] += 1
            continue
        if email in blocked:
            skipped[SkipReason.DO_NOT_MESSAGE] += 1
            continue
        if email in seen:
            skipped[SkipReason.DUPLICATE] += 1
            continue
        seen.add(email)
        yield AudienceEntry(
            user, email, user.first_name or "", user.full_name, None)

    list_ids = list(campaign.contact_lists.filter(
        is_active=True).values_list("pk", flat=True))
    if not list_ids:
        return
    contacts = EmailContact.objects.filter(
        contact_list_id__in=list_ids).order_by("contact_list_id", "id")
    for contact in contacts.iterator(chunk_size=1000):
        email = contact.email
        if email in opted_out:
            skipped[SkipReason.OPTED_OUT] += 1
            continue
        if email in blocked:
            skipped[SkipReason.DO_NOT_MESSAGE] += 1
            continue
        if email in seen:
            skipped[SkipReason.DUPLICATE] += 1
            continue
        seen.add(email)
        first, full = _split_name(contact.name)
        yield AudienceEntry(
            None, email, first, full, contact.contact_list_id)


def render_entry(subject, body, entry):
    """Fill the placeholders for one audience entry."""
    return (
        templates.one_line(templates.render_message(
            subject, first_name=entry.first_name,
            full_name=entry.full_name)),
        templates.render_message(
            body, first_name=entry.first_name, full_name=entry.full_name,
            escape=True),
    )


def preview_campaign(campaign):
    """
    Who would get the message right now. Sends nothing and stores
    nothing.
    """
    if campaign.status not in (
            CampaignStatus.DRAFT, CampaignStatus.SCHEDULED):
        raise ValidationError(
            "This campaign has already started; read its progress instead.")
    skipped = Counter()
    recipients = 0
    from_lists = 0
    samples = []
    for entry in iter_audience(campaign, skipped):
        subject, body = render_entry(campaign.subject, campaign.body, entry)
        recipients += 1
        from_lists += entry.user is None
        if len(samples) < MAX_SUBJECT_PREVIEW_SAMPLES:
            samples.append({
                "email": entry.email, "subject": subject, "body": body})
    warnings = []
    for problem in (unsubscribe_configuration_problem(), one_click_warning()):
        if problem:
            warnings.append(problem)
    if recipients == 0:
        warnings.append("No customer would receive this message.")
    return {
        "recipients": recipients,
        "from_customers": recipients - from_lists,
        "from_lists": from_lists,
        "skipped": dict(skipped),
        "skipped_total": sum(skipped.values()),
        "samples": samples,
        "warnings": warnings,
    }


# --- starting, scheduling, cancelling ------------------------------------

def _snapshot(campaign):
    """Store the audience as recipients; return (count, skipped)."""
    skipped = Counter()
    chunk = []
    total = 0
    for entry in iter_audience(campaign, skipped):
        chunk.append(EmailCampaignRecipient(
            campaign=campaign,
            user=entry.user,
            email=entry.email,
            is_imported=entry.user is None,
            name=entry.full_name if entry.user is None else "",
            contact_list_id=entry.contact_list_id))
        if len(chunk) >= SNAPSHOT_CHUNK:
            EmailCampaignRecipient.objects.bulk_create(chunk)
            total += len(chunk)
            chunk = []
    if chunk:
        EmailCampaignRecipient.objects.bulk_create(chunk)
        total += len(chunk)
    return total, dict(skipped)


# A campaign can be edited, sent and rescheduled until it starts: it has
# no audience snapshot or messages before that.
EDITABLE_STATUSES = (CampaignStatus.DRAFT, CampaignStatus.SCHEDULED)


def _begin(campaign, now, allow_empty):
    """Snapshot the audience and start sending (campaign is locked)."""
    total, skipped = _snapshot(campaign)
    if total == 0 and not allow_empty:
        raise ValidationError(
            "No customer would receive this message, so nothing was sent.")
    campaign.total_recipients = total
    campaign.skipped = skipped
    campaign.started_at = now
    if total == 0:
        campaign.status = CampaignStatus.COMPLETED
        campaign.finished_at = now
    else:
        campaign.status = CampaignStatus.SENDING
        campaign.next_batch_at = now
    campaign.save()


def _kick_dispatcher():
    """Best effort: do not wait for the next Beat tick to start."""
    from email_api.tasks import dispatch_email_campaigns_task
    try:
        dispatch_email_campaigns_task.delay()
    except Exception:
        logger.warning(
            "Could not start the campaign dispatcher; Beat will.",
            exc_info=True)


@transaction.atomic
def start_campaign(campaign_id, user, scheduled_at=None, now=None):
    """
    Send a DRAFT campaign now, or schedule it. A SCHEDULED campaign (not
    started yet, so it has no audience snapshot) can be given a new time
    or sent now instead. The campaign row is locked, so a double click
    cannot take the audience snapshot twice. Returns `(campaign, warnings)`.
    """
    now = now or timezone.now()
    campaign = EmailCampaign.objects.select_for_update().get(pk=campaign_id)
    if campaign.status not in EDITABLE_STATUSES:
        raise ValidationError(
            f"Only a draft or scheduled campaign can be sent (this one "
            f"is {campaign.get_status_display().lower()}).")
    templates.validate_template_subject(campaign.subject)
    templates.validate_template_body(campaign.body)
    problem = unsubscribe_configuration_problem()
    if problem:
        raise ValidationError(problem)
    if campaign.audience_type == AudienceType.SELECTED \
            and not campaign.customers.exists():
        raise ValidationError("Choose at least one customer.")
    if campaign.audience_type == AudienceType.NONE \
            and not campaign.contact_lists.filter(is_active=True).exists():
        raise ValidationError("Choose at least one imported list.")
    campaign.updated_by = user
    warnings = []
    warning = one_click_warning()
    if warning:
        warnings.append(warning)
    if scheduled_at is not None:
        if scheduled_at < now + MIN_SCHEDULE_LEAD:
            raise ValidationError({
                "scheduled_at": [
                    "Choose a time at least a minute from now."]})
        campaign.status = CampaignStatus.SCHEDULED
        campaign.scheduled_at = scheduled_at
        campaign.save()
    else:
        campaign.scheduled_at = None
        _begin(campaign, now, allow_empty=False)
        transaction.on_commit(_kick_dispatcher)
    return campaign, warnings


@transaction.atomic
def cancel_campaign(campaign_id, user, now=None):
    """
    Stop a DRAFT, SCHEDULED or SENDING campaign. Recipients not yet
    dispatched are cancelled, and a message created but not yet picked up
    by the send task is failed instead of sent. A message already handed
    to the SMTP server cannot be recalled.
    """
    now = now or timezone.now()
    campaign = EmailCampaign.objects.select_for_update().get(pk=campaign_id)
    if campaign.status not in (
            CampaignStatus.DRAFT, CampaignStatus.SCHEDULED,
            CampaignStatus.SENDING):
        raise ValidationError(
            f"A {campaign.get_status_display().lower()} campaign cannot "
            "be cancelled.")
    campaign.recipients.filter(status=RecipientStatus.PENDING).update(
        status=RecipientStatus.CANCELLED)
    unsent = list(EmailLog.objects.filter(
        campaign=campaign, status=EmailStatus.PENDING,
        campaign_recipient__isnull=False,
    ).values_list("pk", flat=True))
    EmailLog.objects.filter(
        pk__in=unsent, status=EmailStatus.PENDING,
    ).update(
        status=EmailStatus.FAILED,
        error_message="The campaign was cancelled before this was sent.",
        updated_at=now)
    # Never attempted, so "cancelled", not "failed", in the progress.
    campaign.recipients.filter(email_log_id__in=unsent).update(
        status=RecipientStatus.CANCELLED)
    campaign.status = CampaignStatus.CANCELLED
    campaign.finished_at = now
    campaign.next_batch_at = None
    campaign.updated_by = user
    campaign.save()
    return campaign


def send_test(campaign, email, user):
    """One real email of the campaign text to `email`, to check it."""
    problem = unsubscribe_configuration_problem()
    if problem:
        raise ValidationError(problem)
    subject = templates.one_line(
        templates.render_for_user(campaign.subject, user))
    body = templates.render_for_user(campaign.body, user, escape=True)
    human_url, one_click_url = unsubscribe_links(email)
    html_body = body + unsubscribe_footer_html(human_url)
    text_body = plain_text(body) + unsubscribe_footer_text(human_url)
    return EmailService.queue(
        email_type=EmailType.CAMPAIGN,
        recipient=email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        metadata={
            "campaign_id": campaign.pk,
            "test": True,
            "unsubscribe_one_click_url": one_click_url,
        },
    )


# --- the dispatcher -------------------------------------------------------

def _render_recipient(subject, body, recipient):
    if recipient.is_imported:
        first, full = _split_name(recipient.name)
        return (
            templates.one_line(templates.render_message(
                subject, first_name=first, full_name=full)),
            templates.render_message(
                body, first_name=first, full_name=full, escape=True),
        )
    return (
        templates.one_line(
            templates.render_for_user(subject, recipient.user)),
        templates.render_for_user(body, recipient.user, escape=True),
    )


def _skip_reason(recipient, opted_out, blocked):
    """Why a pending recipient must no longer be messaged, or ""."""
    if recipient.email in blocked:
        return SkipReason.DO_NOT_MESSAGE
    if recipient.is_imported:
        # An imported contact has no account: only the opt-out of a
        # customer with the same address can still stop it.
        return SkipReason.OPTED_OUT if recipient.email in opted_out else ""
    user = recipient.user
    if user is None or not user.is_active or user.is_deleted:
        return SkipReason.INACTIVE
    profile = getattr(user, "customer_profile", None)
    if profile is None or not profile.is_active:
        return SkipReason.INACTIVE
    if profile.sms_marketing_opt_out or recipient.email in opted_out:
        return SkipReason.OPTED_OUT
    return ""


def _dispatch_logs(log_ids):
    for log_id in log_ids:
        dispatch_send_task(log_id, {}, raise_errors=False)


def _dispatch_batch(campaign_id, now):
    """Send one batch of one campaign. Returns the number dispatched."""
    batch_size = max(1, settings.EMAIL_CAMPAIGN_BATCH_SIZE)
    gap = timedelta(seconds=max(0, settings.EMAIL_CAMPAIGN_BATCH_INTERVAL))
    with transaction.atomic():
        campaign = (
            EmailCampaign.objects.select_for_update(skip_locked=True)
            .filter(
                pk=campaign_id,
                status=CampaignStatus.SENDING,
                next_batch_at__lte=now,
            ).first())
        if campaign is None:
            return 0
        pending = list(
            EmailCampaignRecipient.objects
            .select_for_update(skip_locked=True, of=("self",))
            .select_related("user__customer_profile")
            .filter(campaign=campaign, status=RecipientStatus.PENDING)
            .order_by("id")[:batch_size])

        opted_out = opted_out_emails()
        blocked = do_not_email_addresses()
        logs = []
        sendable = []
        for recipient in pending:
            reason = _skip_reason(recipient, opted_out, blocked)
            if reason:
                recipient.status = RecipientStatus.SKIPPED
                recipient.skip_reason = reason
                continue
            subject, body = _render_recipient(
                campaign.subject, campaign.body, recipient)
            human_url, one_click_url = unsubscribe_links(recipient.email)
            logs.append(EmailLog(
                email_type=EmailType.CAMPAIGN,
                status=EmailStatus.PENDING,
                recipient=recipient.email,
                sender=settings.DEFAULT_FROM_EMAIL,
                subject=subject,
                provider="smtp",
                related_user=recipient.user,
                campaign=campaign,
                metadata={
                    "campaign_id": campaign.pk,
                    "html_body": body + unsubscribe_footer_html(human_url),
                    "text_body": (
                        plain_text(body)
                        + unsubscribe_footer_text(human_url)),
                    "unsubscribe_one_click_url": one_click_url,
                },
            ))
            sendable.append(recipient)
        EmailLog.objects.bulk_create(logs)
        for recipient, log in zip(sendable, logs):
            recipient.email_log = log
            recipient.status = RecipientStatus.DISPATCHED
            recipient.dispatched_at = now
        EmailCampaignRecipient.objects.bulk_update(
            pending, ["status", "skip_reason", "email_log", "dispatched_at"])

        log_ids = [log.pk for log in logs]
        transaction.on_commit(lambda: _dispatch_logs(log_ids))

        if EmailCampaignRecipient.objects.filter(
                campaign=campaign, status=RecipientStatus.PENDING).exists():
            campaign.next_batch_at = timezone.now() + gap
        else:
            campaign.status = CampaignStatus.COMPLETED
            campaign.finished_at = timezone.now()
            campaign.next_batch_at = None
        campaign.save(update_fields=[
            "status", "finished_at", "next_batch_at", "updated_at"])
        return len(log_ids)


def run_campaign_dispatch(now=None):
    """
    One Beat tick: start scheduled campaigns that are due, then send the
    next batch of every campaign that is due for one.
    """
    now = now or timezone.now()
    started = 0
    for campaign_id in list(EmailCampaign.objects.filter(
            status=CampaignStatus.SCHEDULED, scheduled_at__lte=now,
    ).values_list("pk", flat=True)):
        with transaction.atomic():
            campaign = (
                EmailCampaign.objects.select_for_update(skip_locked=True)
                .filter(pk=campaign_id, status=CampaignStatus.SCHEDULED)
                .first())
            if campaign is None:
                continue
            _begin(campaign, now, allow_empty=True)
            started += 1

    dispatched = 0
    for campaign_id in list(EmailCampaign.objects.filter(
            status=CampaignStatus.SENDING, next_batch_at__lte=now,
    ).values_list("pk", flat=True)):
        try:
            dispatched += _dispatch_batch(campaign_id, now)
        except Exception:
            logger.exception(
                "Email campaign %s: a batch failed; it will be retried "
                "on the next tick.", campaign_id)
    return {"started": started, "dispatched": dispatched}


# --- progress -------------------------------------------------------------

def with_progress(queryset):
    """Annotate campaigns with how many recipients are in each state."""
    in_flight = [EmailStatus.PENDING, EmailStatus.PROCESSING]

    def count(**conditions):
        return Count("recipients", filter=Q(**conditions))

    return queryset.annotate(
        n_pending=count(recipients__status=RecipientStatus.PENDING),
        n_in_progress=count(
            recipients__status=RecipientStatus.DISPATCHED,
            recipients__email_log__status__in=in_flight),
        n_sent=count(
            recipients__status=RecipientStatus.DISPATCHED,
            recipients__email_log__status=EmailStatus.SENT),
        n_failed=count(
            recipients__status=RecipientStatus.DISPATCHED,
            recipients__email_log__status=EmailStatus.FAILED),
        n_skipped=count(recipients__status=RecipientStatus.SKIPPED),
        n_cancelled=count(recipients__status=RecipientStatus.CANCELLED),
    )
