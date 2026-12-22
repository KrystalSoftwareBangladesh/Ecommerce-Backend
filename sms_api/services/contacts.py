# sms_api/services/contacts.py
"""
Imported contact lists and the do-not-message list (issue #708).

One parser (`parse_contacts`) serves both the import preview and the real
import, so they can never disagree. Numbers are normalised like everywhere
else, then checked against the deployment's stored-phone pattern
(`USER_PHONE_PATTERN`): a spreadsheet often drops a leading 0, which would
otherwise turn a local number into a wrong international one.
"""
import csv
import io
import re

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from rest_framework.exceptions import ValidationError

from customer_api.models import CustomerProfile
from EcommerceBackend.core.phone import normalize_phone

from sms_api.constants import CampaignStatus
from sms_api.models import SmsContact, SmsContactList, SmsDoNotMessage
from sms_api.services.campaign import (
    canonical_phone,
    do_not_message_phones,
)

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_SHEET_ROWS = 100000
MAX_SHEET_COLUMNS = 10
XLSX_SIGNATURE = b"PK\x03\x04"
XLS_SIGNATURE = b"\xd0\xcf\x11\xe0"
BULK_CHUNK = 1000
MAX_NAME_LENGTH = 120
SAMPLE_INVALID = 20

PHONE_HEADERS = {"phone", "phone number", "phone_number", "mobile",
                 "mobile number", "mobile_number", "number", "msisdn"}
NAME_HEADERS = {"name", "full name", "full_name", "first name",
                "first_name", "customer", "customer name"}
CONSENT_MESSAGE = (
    "Confirm that these people agreed to receive promotional SMS.")


# --- parsing ----------------------------------------------------------

def _sheet_cell(value):
    """A spreadsheet cell as text; a whole number has no trailing ".0"."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _xlsx_to_text(data):
    """The first sheet of an .xlsx workbook as CSV text (issue #714)."""
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(
            io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.worksheets[0]
        out = io.StringIO()
        writer = csv.writer(out)
        for index, row in enumerate(
                sheet.iter_rows(max_col=MAX_SHEET_COLUMNS, values_only=True)):
            if index >= MAX_SHEET_ROWS:
                raise ValidationError(
                    f"The sheet has too many rows (maximum "
                    f"{MAX_SHEET_ROWS}).")
            cells = [_sheet_cell(value) for value in row]
            if any(cells):
                writer.writerow(cells)
        workbook.close()
    except ValidationError:
        raise
    except Exception:
        raise ValidationError(
            "The Excel file could not be read. Save it as .xlsx or CSV "
            "(UTF-8) and try again.")
    return out.getvalue()


def decode_upload(data):
    """
    Bytes of an uploaded file to text: an .xlsx workbook (first sheet) or
    UTF-8 CSV/text, with or without a BOM.
    """
    if len(data) > MAX_IMPORT_BYTES:
        raise ValidationError(
            f"The file is too large (maximum "
            f"{MAX_IMPORT_BYTES // (1024 * 1024)} MB).")
    if data.startswith(XLSX_SIGNATURE):
        return _xlsx_to_text(data)
    if data.startswith(XLS_SIGNATURE):
        raise ValidationError(
            "Old Excel files (.xls) are not supported. Save the file as "
            ".xlsx or CSV and try again.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError(
            "The file is not UTF-8 text. Save it as .xlsx or CSV (UTF-8) "
            "and try again.")


def _has_number(cells):
    return any(len(re.sub(r"\D", "", cell)) >= 7 for cell in cells)


def _looks_like_number(cell):
    return len(re.sub(r"\D", "", cell)) >= 7


def _clean_name(value):
    # A name is never a phone number: it would end up in the SMS text.
    name = " ".join((value or "").split())[:MAX_NAME_LENGTH]
    return "" if re.search(r"\d{7,}", re.sub(r"[\s\-]", "", name)) else name


def _invalid_reason(raw, phone):
    if not phone:
        return "Not a valid phone number."
    if not re.match(settings.USER_PHONE_PATTERN, phone):
        return (
            f"{settings.USER_PHONE_MESSAGE} A spreadsheet may have removed "
            "a leading 0 from this number.")
    return ""


def _with_leading_zero(raw):
    """
    The stored form of a number whose leading 0 a spreadsheet removed, or
    "". The digits are completed as login completes a local number
    (`USER_PHONE_LOGIN_PREFIX` + "0" + digits) and accepted only if that
    matches `USER_PHONE_PATTERN`. A number that starts with `+` or `0` is
    never touched.
    """
    digits = normalize_phone(raw)
    if not digits or digits.startswith(("+", "0")):
        return ""
    candidate = f"{settings.USER_PHONE_LOGIN_PREFIX}0{digits}"
    return candidate if re.match(settings.USER_PHONE_PATTERN, candidate) \
        else ""


def parse_contacts(text, add_leading_zero=False):
    """
    Parse CSV or pasted text into contacts.

    The header row is optional. With a header, the phone column is
    `phone`/`mobile`/`number` and the name column `name`; without one, the
    first column is the phone and the second the name. Returns
    `{"rows": [(phone, name), ...], "invalid": [...], "invalid_total": n,
    "duplicates": n, "leading_zero_added": n, "total_rows": n}` where `rows`
    holds each valid number once (the first occurrence wins). With
    `add_leading_zero`, a number that is invalid as written is retried with
    the leading 0 a spreadsheet may have removed (`leading_zero_added`
    counts those that were saved by it).
    """
    text = (text or "").strip("﻿\r\n ")
    if not text.strip():
        raise ValidationError("Add a file or paste some phone numbers.")
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    records = list(csv.reader(io.StringIO(text), dialect))

    phone_idx, name_idx, first_data, has_header = 0, 1, 0, False
    first = [cell.strip() for cell in records[0]] if records else []
    if first and not _has_number(first):
        lowered = [cell.lower() for cell in first]
        phone_cols = [i for i, c in enumerate(lowered) if c in PHONE_HEADERS]
        if not phone_cols:
            raise ValidationError(
                "The first row looks like a header but has no phone "
                "column. Name it 'phone'.")
        phone_idx = phone_cols[0]
        named = [i for i, c in enumerate(lowered) if c in NAME_HEADERS]
        name_idx = named[0] if named else None
        first_data = 1
        has_header = True

    rows, seen = [], set()
    invalid, invalid_total, duplicates, total = [], 0, 0, 0
    leading_zero_added = 0
    for number, record in enumerate(records, start=1):
        if number <= first_data:
            continue
        cells = [cell.strip() for cell in record]
        if not any(cells):
            continue
        if not has_header and sum(map(_looks_like_number, cells)) > 1:
            # Several numbers on one line (a comma-separated paste, or a
            # row copied from a spreadsheet): each is its own contact,
            # never a "name".
            entries = [(c, "") for c in cells if c]
        else:
            raw = cells[phone_idx] if phone_idx < len(cells) else ""
            name = ""
            if name_idx is not None and name_idx < len(cells):
                name = _clean_name(cells[name_idx])
            entries = [(raw, name)]
        for raw, name in entries:
            total += 1
            phone = canonical_phone(raw)
            reason = _invalid_reason(raw, phone)
            fixed = False
            if reason and add_leading_zero:
                repaired = _with_leading_zero(raw)
                if repaired:
                    phone, reason, fixed = repaired, "", True
            if reason:
                invalid_total += 1
                if len(invalid) < SAMPLE_INVALID:
                    invalid.append(
                        {"row": number, "value": raw[:40], "reason": reason})
                continue
            if phone in seen:
                duplicates += 1
                continue
            seen.add(phone)
            rows.append((phone, name))
            leading_zero_added += fixed
    return {
        "rows": rows,
        "invalid": invalid,
        "invalid_total": invalid_total,
        "duplicates": duplicates,
        "leading_zero_added": leading_zero_added,
        "total_rows": total,
    }


# --- analysis ---------------------------------------------------------

def _customer_phones():
    phones = set()
    profiles = CustomerProfile.objects.filter(
        is_active=True).select_related("user").iterator(chunk_size=1000)
    for profile in profiles:
        for raw in (profile.user.phone, profile.phone):
            phone = canonical_phone(raw)
            if phone:
                phones.add(phone)
    return phones


def analyze_import(parsed, contact_list=None):
    """
    What an import would do, without saving anything. Numbers on the
    do-not-message list are skipped; numbers already in the list (when
    appending) are not added twice; numbers of existing customers are kept
    (the customer wins when a campaign is sent).
    """
    phones = [phone for phone, _ in parsed["rows"]]
    blocked = do_not_message_phones() & set(phones)
    existing = set()
    if contact_list is not None:
        existing = set(SmsContact.objects.filter(
            contact_list=contact_list, phone__in=phones
        ).values_list("phone", flat=True))
    new = [(p, n) for p, n in parsed["rows"]
           if p not in blocked and p not in existing]
    customers = _customer_phones() & {p for p, _ in new}
    return {
        "total_rows": parsed["total_rows"],
        "valid": len(parsed["rows"]),
        "to_add": len(new),
        "duplicates_in_file": parsed["duplicates"],
        "leading_zero_added": parsed["leading_zero_added"],
        "already_in_list": len(existing),
        "do_not_message": len(blocked),
        "already_customers": len(customers),
        "invalid": parsed["invalid_total"],
        "invalid_rows": parsed["invalid"],
        "samples": [{"phone": p, "name": n} for p, n in new[:5]],
        "_new": new,
    }


def import_preview(text, contact_list=None, add_leading_zero=False):
    """The preview shown before confirming an import."""
    report = analyze_import(
        parse_contacts(text, add_leading_zero), contact_list)
    report.pop("_new")
    return report


# --- saving -----------------------------------------------------------

def _require_consent(consent_confirmed):
    if consent_confirmed is not True:
        raise ValidationError({"consent_confirmed": [CONSENT_MESSAGE]})


def _insert(contact_list, new, user, source):
    """Add numbers, each recording who confirmed consent, when, and from
    which source (this import's, not necessarily the list's)."""
    now = timezone.now()
    for start in range(0, len(new), BULK_CHUNK):
        SmsContact.objects.bulk_create(
            [SmsContact(
                contact_list=contact_list, phone=p, name=n,
                consent_source=source, consent_confirmed_by=user,
                consent_confirmed_at=now)
             for p, n in new[start:start + BULK_CHUNK]],
            ignore_conflicts=True)


@transaction.atomic
def create_contact_list(name, source, consent_confirmed, text, user,
                        add_leading_zero=False):
    """Create a list from an import. Returns `(list, report)`."""
    _require_consent(consent_confirmed)
    report = analyze_import(parse_contacts(text, add_leading_zero))
    new = report.pop("_new")
    if not new:
        raise ValidationError(
            {"file": ["No valid phone numbers to import."]})
    contact_list = SmsContactList.objects.create(
        name=name, source=source, consent_confirmed=True,
        created_by=user, updated_by=user)
    _insert(contact_list, new, user, source)
    return contact_list, report


@transaction.atomic
def append_contacts(contact_list, consent_confirmed, text, user,
                    add_leading_zero=False, source=""):
    """
    Add an import to a list. Returns the report. The consent confirmation
    is recorded on each added contact with ``source`` (the list's own
    source when none is given); the list itself keeps its original one.
    """
    _require_consent(consent_confirmed)
    locked = SmsContactList.objects.select_for_update().get(
        pk=contact_list.pk, is_active=True)
    report = analyze_import(parse_contacts(text, add_leading_zero), locked)
    new = report.pop("_new")
    if not new:
        raise ValidationError(
            {"file": ["No new valid phone numbers to add."]})
    _insert(
        locked, new, user, (source or "").strip() or locked.source)
    locked.updated_by = user
    locked.save(update_fields=["updated_by", "updated_at"])
    return report


@transaction.atomic
def delete_contact_list(contact_list, user):
    """
    Delete a list and its contacts. Refused while a draft, scheduled or
    sending campaign uses it. Sent history is unaffected: recipients keep
    their own copy of the number and name.
    """
    locked = SmsContactList.objects.select_for_update().get(
        pk=contact_list.pk)
    in_use = locked.campaigns.filter(status__in=[
        CampaignStatus.DRAFT, CampaignStatus.SCHEDULED,
        CampaignStatus.SENDING]).values_list("name", flat=True)
    if in_use:
        raise ValidationError(
            "This list is used by an unfinished campaign: "
            + ", ".join(in_use) + ". Cancel or finish it first.")
    locked.contacts.all().delete()
    locked.updated_by = user
    locked.save(update_fields=["updated_by", "updated_at"])
    locked.soft_delete()
    return locked


# --- do-not-message ---------------------------------------------------

def add_do_not_message(phone, note, user):
    """Put a number on the do-not-message list."""
    canonical = canonical_phone(phone)
    reason = _invalid_reason(phone, canonical)
    if reason:
        raise ValidationError({"phone": [reason]})
    if SmsDoNotMessage.objects.filter(phone=canonical).exists():
        raise ValidationError(
            {"phone": ["This number is already on the list."]})
    return SmsDoNotMessage.objects.create(
        phone=canonical, note=(note or "").strip()[:200], created_by=user)
