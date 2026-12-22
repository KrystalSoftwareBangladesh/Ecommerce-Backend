# sms_api/services/campaign.py
"""
Bulk SMS campaigns (issue #706).

A campaign starts (now, or at its scheduled time) by taking a snapshot of
its audience as `SmsCampaignRecipient` rows. No message exists yet: the
Beat dispatcher (`run_campaign_dispatch`) turns the next
`SMS_CAMPAIGN_BATCH_SIZE` pending recipients into `SmsLog`s, waits
`SMS_CAMPAIGN_BATCH_INTERVAL` seconds and repeats. Because progress lives in
the database (`next_batch_at`, recipient status), it resumes by itself after
a restart and never sends a number twice.
"""
import logging
from collections import Counter, namedtuple
from datetime import timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from rest_framework.exceptions import ValidationError

from customer_api.models import CustomerProfile

from user_api.credentials import phone_candidates

from sms_api.constants import (
    AudienceType,
    CampaignStatus,
    RecipientStatus,
    SkipReason,
    SmsStatus,
    SmsType,
)
from sms_api.models import (
    SmsCampaign,
    SmsCampaignRecipient,
    SmsContact,
    SmsDoNotMessage,
    SmsLog,
)
from sms_api.services import templates
from sms_api.services.sms import SmsService, dispatch_send_task

logger = logging.getLogger(__name__)

QUIET_HOURS_START = 9   # before this local hour: warn
QUIET_HOURS_END = 21    # from this local hour: warn
MIN_SCHEDULE_LEAD = timedelta(minutes=1)
SNAPSHOT_CHUNK = 1000


# --- phones -----------------------------------------------------------

def canonical_phone(raw):
    """
    The one form used to compare numbers: `+8801712345678` for
    `01712345678`, `8801712345678` and `+88 017-1234 5678` alike. "" when
    the value is not a valid phone. This decides both the distinct-number
    rule and the opt-out guarantee.
    """
    candidates = phone_candidates(raw)
    return candidates[0] if candidates else ""


def opted_out_phones():
    """Every number of every customer who opted out of promotional SMS."""
    phones = set()
    profiles = CustomerProfile.objects.filter(
        sms_marketing_opt_out=True).select_related("user")
    for profile in profiles:
        for raw in (profile.user.phone, profile.phone):
            phone = canonical_phone(raw)
            if phone:
                phones.add(phone)
    return phones


def do_not_message_phones():
    """Every number on the do-not-message list (canonical)."""
    return set(SmsDoNotMessage.objects.values_list("phone", flat=True))


# --- audience ---------------------------------------------------------

# One person to message. `user` is None for an imported contact.
AudienceEntry = namedtuple(
    "AudienceEntry",
    ["user", "phone", "first_name", "full_name", "contact_list_id"])


def _profiles(campaign):
    profiles = CustomerProfile.objects.select_related("user").order_by("id")
    if campaign.audience_type == AudienceType.SELECTED:
        return profiles.filter(sms_campaigns=campaign)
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
    distinct number, and count the others in `skipped` (a Counter keyed by
    `SkipReason`). Customers come first (the lowest customer id wins), then
    the imported contacts, so a customer always wins over a contact with the
    same number. A number whose customer opted out, or that is on the
    do-not-message list, is never included. Everyone chosen by hand is
    accounted for; for "all customers", inactive accounts are simply not
    part of the audience.
    """
    opted_out = opted_out_phones()
    blocked = do_not_message_phones()
    seen = set()
    for profile in _profiles(campaign).iterator(chunk_size=500):
        user = profile.user
        if not (profile.is_active and user.is_active
                and not user.is_deleted):
            skipped[SkipReason.INACTIVE] += 1
            continue
        raw = user.phone or profile.phone
        if not (raw or "").strip():
            skipped[SkipReason.NO_PHONE] += 1
            continue
        phone = canonical_phone(raw)
        if not phone:
            skipped[SkipReason.INVALID_PHONE] += 1
            continue
        if profile.sms_marketing_opt_out or phone in opted_out:
            skipped[SkipReason.OPTED_OUT] += 1
            continue
        if phone in blocked:
            skipped[SkipReason.DO_NOT_MESSAGE] += 1
            continue
        if phone in seen:
            skipped[SkipReason.DUPLICATE] += 1
            continue
        seen.add(phone)
        yield AudienceEntry(
            user, phone, user.first_name or "", user.full_name, None)

    list_ids = list(campaign.contact_lists.filter(
        is_active=True).values_list("pk", flat=True))
    if not list_ids:
        return
    contacts = SmsContact.objects.filter(
        contact_list_id__in=list_ids).order_by("contact_list_id", "id")
    for contact in contacts.iterator(chunk_size=1000):
        phone = contact.phone
        if phone in opted_out:
            skipped[SkipReason.OPTED_OUT] += 1
            continue
        if phone in blocked:
            skipped[SkipReason.DO_NOT_MESSAGE] += 1
            continue
        if phone in seen:
            skipped[SkipReason.DUPLICATE] += 1
            continue
        seen.add(phone)
        first, full = _split_name(contact.name)
        yield AudienceEntry(
            None, phone, first, full, contact.contact_list_id)


def render_entry(message, entry):
    """Fill the placeholders for one audience entry."""
    return templates.render_message(
        message, first_name=entry.first_name, full_name=entry.full_name)


def campaign_warnings(message, when=None):
    """Things worth knowing before sending; they never block a send."""
    warnings = []
    size = templates.describe_sms(templates.render_message(message))
    if size["encoding"] == "Unicode":
        warnings.append(
            "This message contains characters outside the standard SMS "
            "alphabet (for example an em dash or Bangla), so it is sent as "
            "Unicode: 70 characters per SMS instead of 160, which costs "
            "more per customer.")
    if when is not None:
        local = when.astimezone(ZoneInfo(settings.SMS_CAMPAIGN_TIMEZONE))
        if not (QUIET_HOURS_START <= local.hour < QUIET_HOURS_END):
            warnings.append(
                f"It will be sent at {local:%H:%M} "
                f"({settings.SMS_CAMPAIGN_TIMEZONE}), outside "
                f"{QUIET_HOURS_START:02d}:00-{QUIET_HOURS_END:02d}:00, "
                "when customers may not want an SMS.")
    return warnings


def preview_campaign(campaign):
    """
    Who would get the message right now, and what it would cost in SMS
    parts. Sends nothing and stores nothing.
    """
    if campaign.status not in (
            CampaignStatus.DRAFT, CampaignStatus.SCHEDULED):
        raise ValidationError(
            "This campaign has already started; read its progress instead.")
    skipped = Counter()
    recipients = 0
    from_lists = 0
    total_parts = 0
    samples = []
    for entry in iter_audience(campaign, skipped):
        message = render_entry(campaign.message, entry)
        size = templates.describe_sms(message)
        recipients += 1
        from_lists += entry.user is None
        total_parts += size["parts"]
        if len(samples) < 3:
            samples.append(
                {"phone": entry.phone, "message": message, **size})
    warnings = campaign_warnings(
        campaign.message, campaign.scheduled_at or timezone.now())
    if recipients == 0:
        warnings.append("No customer would receive this message.")
    return {
        "recipients": recipients,
        "from_customers": recipients - from_lists,
        "from_lists": from_lists,
        "skipped": dict(skipped),
        "skipped_total": sum(skipped.values()),
        "total_parts": total_parts,
        "samples": samples,
        "warnings": warnings,
    }


# --- starting, scheduling, cancelling ---------------------------------

def _snapshot(campaign):
    """Store the audience as recipients; return (count, skipped)."""
    skipped = Counter()
    chunk = []
    total = 0
    for entry in iter_audience(campaign, skipped):
        chunk.append(SmsCampaignRecipient(
            campaign=campaign,
            user=entry.user,
            phone=entry.phone,
            is_imported=entry.user is None,
            name=entry.full_name if entry.user is None else "",
            contact_list_id=entry.contact_list_id))
        if len(chunk) >= SNAPSHOT_CHUNK:
            SmsCampaignRecipient.objects.bulk_create(chunk)
            total += len(chunk)
            chunk = []
    if chunk:
        SmsCampaignRecipient.objects.bulk_create(chunk)
        total += len(chunk)
    return total, dict(skipped)


# A campaign can be edited, sent and rescheduled until it starts: it has
# no audience snapshot or messages before that (issue #757).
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
    from sms_api.tasks import dispatch_sms_campaigns_task
    try:
        dispatch_sms_campaigns_task.delay()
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
    campaign = SmsCampaign.objects.select_for_update().get(pk=campaign_id)
    if campaign.status not in EDITABLE_STATUSES:
        raise ValidationError(
            f"Only a draft or scheduled campaign can be sent (this one "
            f"is {campaign.get_status_display().lower()}).")
    templates.validate_template_body(campaign.message)
    if campaign.audience_type == AudienceType.SELECTED \
            and not campaign.customers.exists():
        raise ValidationError("Choose at least one customer.")
    if campaign.audience_type == AudienceType.NONE \
            and not campaign.contact_lists.filter(is_active=True).exists():
        raise ValidationError("Choose at least one imported list.")
    campaign.updated_by = user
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
    return campaign, campaign_warnings(
        campaign.message, scheduled_at or now)


@transaction.atomic
def cancel_campaign(campaign_id, user, now=None):
    """
    Stop a DRAFT, SCHEDULED or SENDING campaign. Recipients not yet
    dispatched are cancelled, and a message created but not yet picked up
    by the send task is failed instead of sent. A message already handed
    to the gateway cannot be recalled.

    A COMPLETED campaign (its last batch was created) can still be
    cancelled while some of its messages are PENDING: those are failed
    the same way. Once every message has left PENDING there is nothing
    left to stop and it is refused (issue #867).
    """
    now = now or timezone.now()
    campaign = SmsCampaign.objects.select_for_update().get(pk=campaign_id)
    unsent_logs = SmsLog.objects.filter(
        campaign=campaign, status=SmsStatus.PENDING,
        campaign_recipient__isnull=False)
    open_statuses = (
        CampaignStatus.DRAFT, CampaignStatus.SCHEDULED,
        CampaignStatus.SENDING)
    cancellable = campaign.status in open_statuses or (
        campaign.status == CampaignStatus.COMPLETED
        and unsent_logs.exists())
    if not cancellable:
        raise ValidationError(
            f"A {campaign.get_status_display().lower()} campaign cannot "
            "be cancelled.")
    campaign.recipients.filter(status=RecipientStatus.PENDING).update(
        status=RecipientStatus.CANCELLED)
    unsent = list(unsent_logs.values_list("pk", flat=True))
    SmsLog.objects.filter(pk__in=unsent, status=SmsStatus.PENDING).update(
        status=SmsStatus.FAILED,
        error_message="The campaign was cancelled before this was sent.",
        updated_at=now)
    # Never attempted, so "cancelled", not "failed", in the progress.
    campaign.recipients.filter(sms_log_id__in=unsent).update(
        status=RecipientStatus.CANCELLED)
    campaign.status = CampaignStatus.CANCELLED
    campaign.finished_at = now
    campaign.next_batch_at = None
    campaign.updated_by = user
    campaign.save()
    return campaign


def send_test(campaign, phone, user):
    """One real SMS of the campaign text to `phone`, to check it."""
    message = templates.render_for_user(campaign.message, user)
    return SmsService.queue(
        sms_type=SmsType.CAMPAIGN,
        recipient=phone,
        message=message,
        created_by=user,
        campaign=campaign,
        sender_type=campaign.sender_type,
        metadata={"campaign_id": campaign.pk, "test": True},
    )


# --- the dispatcher ---------------------------------------------------

def _dispatch_batch(campaign_id, now):
    """Send one batch of one campaign. Returns the number dispatched."""
    batch_size = max(1, settings.SMS_CAMPAIGN_BATCH_SIZE)
    gap = timedelta(seconds=max(0, settings.SMS_CAMPAIGN_BATCH_INTERVAL))
    with transaction.atomic():
        campaign = (
            SmsCampaign.objects.select_for_update(skip_locked=True)
            .filter(
                pk=campaign_id,
                status=CampaignStatus.SENDING,
                next_batch_at__lte=now,
            ).first())
        if campaign is None:
            return 0
        pending = list(
            SmsCampaignRecipient.objects
            .select_for_update(skip_locked=True, of=("self",))
            .select_related("user__customer_profile")
            .filter(campaign=campaign, status=RecipientStatus.PENDING)
            .order_by("id")[:batch_size])

        opted_out = opted_out_phones()
        blocked = do_not_message_phones()
        logs = []
        sendable = []
        for recipient in pending:
            reason = _skip_reason(recipient, opted_out, blocked)
            if reason:
                recipient.status = RecipientStatus.SKIPPED
                recipient.skip_reason = reason
                continue
            logs.append(SmsLog(
                sms_type=SmsType.CAMPAIGN,
                status=SmsStatus.PENDING,
                recipient=recipient.phone,
                message=_render_recipient(campaign.message, recipient),
                sender_type=campaign.sender_type,
                provider=settings.SMS_PROVIDER,
                related_user=recipient.user,
                created_by=campaign.created_by,
                campaign=campaign,
                metadata={"campaign_id": campaign.pk},
            ))
            sendable.append(recipient)
        SmsLog.objects.bulk_create(logs)
        for recipient, log in zip(sendable, logs):
            recipient.sms_log = log
            recipient.status = RecipientStatus.DISPATCHED
            recipient.dispatched_at = now
        SmsCampaignRecipient.objects.bulk_update(
            pending, ["status", "skip_reason", "sms_log", "dispatched_at"])

        log_ids = [log.pk for log in logs]
        transaction.on_commit(lambda: _dispatch_logs(log_ids))

        if SmsCampaignRecipient.objects.filter(
                campaign=campaign, status=RecipientStatus.PENDING).exists():
            campaign.next_batch_at = timezone.now() + gap
        else:
            campaign.status = CampaignStatus.COMPLETED
            campaign.finished_at = timezone.now()
            campaign.next_batch_at = None
        campaign.save(update_fields=[
            "status", "finished_at", "next_batch_at", "updated_at"])
        return len(log_ids)


def _render_recipient(message, recipient):
    if recipient.is_imported:
        first, full = _split_name(recipient.name)
        return templates.render_message(
            message, first_name=first, full_name=full)
    return templates.render_for_user(message, recipient.user)


def _skip_reason(recipient, opted_out, blocked):
    """Why a pending recipient must no longer be messaged, or ""."""
    if recipient.phone in blocked:
        return SkipReason.DO_NOT_MESSAGE
    if recipient.is_imported:
        # An imported contact has no account: only the opt-out of a
        # customer with the same number can still stop it.
        return SkipReason.OPTED_OUT if recipient.phone in opted_out else ""
    user = recipient.user
    if user is None or not user.is_active or user.is_deleted:
        return SkipReason.INACTIVE
    profile = getattr(user, "customer_profile", None)
    if profile is None or not profile.is_active:
        return SkipReason.INACTIVE
    if profile.sms_marketing_opt_out or recipient.phone in opted_out:
        return SkipReason.OPTED_OUT
    return ""


def _dispatch_logs(log_ids):
    for log_id in log_ids:
        dispatch_send_task(log_id, raise_errors=False)


def run_campaign_dispatch(now=None):
    """
    One Beat tick: start scheduled campaigns that are due, then send the
    next batch of every campaign that is due for one.
    """
    now = now or timezone.now()
    started = 0
    for campaign_id in list(SmsCampaign.objects.filter(
            status=CampaignStatus.SCHEDULED, scheduled_at__lte=now,
    ).values_list("pk", flat=True)):
        with transaction.atomic():
            campaign = (
                SmsCampaign.objects.select_for_update(skip_locked=True)
                .filter(pk=campaign_id, status=CampaignStatus.SCHEDULED)
                .first())
            if campaign is None:
                continue
            _begin(campaign, now, allow_empty=True)
            started += 1

    dispatched = 0
    for campaign_id in list(SmsCampaign.objects.filter(
            status=CampaignStatus.SENDING, next_batch_at__lte=now,
    ).values_list("pk", flat=True)):
        try:
            dispatched += _dispatch_batch(campaign_id, now)
        except Exception:
            logger.exception(
                "SMS campaign %s: a batch failed; it will be retried on "
                "the next tick.", campaign_id)
    return {"started": started, "dispatched": dispatched}


# --- progress ---------------------------------------------------------

def with_progress(queryset):
    """Annotate campaigns with how many recipients are in each state."""
    in_flight = [SmsStatus.PENDING, SmsStatus.PROCESSING]

    def count(**conditions):
        return Count("recipients", filter=Q(**conditions))

    return queryset.annotate(
        n_pending=count(recipients__status=RecipientStatus.PENDING),
        n_in_progress=count(
            recipients__status=RecipientStatus.DISPATCHED,
            recipients__sms_log__status__in=in_flight),
        n_sent=count(
            recipients__status=RecipientStatus.DISPATCHED,
            recipients__sms_log__status=SmsStatus.SENT),
        n_failed=count(
            recipients__status=RecipientStatus.DISPATCHED,
            recipients__sms_log__status=SmsStatus.FAILED),
        n_skipped=count(recipients__status=RecipientStatus.SKIPPED),
        n_cancelled=count(recipients__status=RecipientStatus.CANCELLED),
    )
