# email_api/services/contacts.py
"""
Imported email contact lists and the do-not-email list, mirroring
`sms_api.services.contacts`.

One parser (`parse_contacts`) serves both the import preview and the real
import, so they can never disagree. There is no "leading zero" recovery
here: that is a phone-only ambiguity (a spreadsheet dropping a leading 0),
with no email equivalent.
"""
import csv
import io

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.db import transaction

from rest_framework.exceptions import ValidationError

from customer_api.models import CustomerProfile

from email_api.constants import CampaignStatus
from email_api.models import EmailContact, EmailContactList, EmailDoNotMessage

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_SHEET_ROWS = 100000
MAX_SHEET_COLUMNS = 10
XLSX_SIGNATURE = b"PK\x03\x04"
XLS_SIGNATURE = b"\xd0\xcf\x11\xe0"
BULK_CHUNK = 1000
MAX_NAME_LENGTH = 120
SAMPLE_INVALID = 20

EMAIL_HEADERS = {"email", "email address", "email_address", "e-mail",
                 "mail"}
NAME_HEADERS = {"name", "full name", "full_name", "first name",
                "first_name", "customer", "customer name"}
CONSENT_MESSAGE = (
    "Confirm that these people agreed to receive promotional email.")


def canonical_email(raw):
    """The one form used to compare addresses: stripped and lower-cased.
    "" when the value is not a valid email."""
    value = (raw or "").strip().lower()
    if not value:
        return ""
    try:
        validate_email(value)
    except DjangoValidationError:
        return ""
    return value


# --- parsing ----------------------------------------------------------

def _sheet_cell(value):
    """A spreadsheet cell as text; a whole number has no trailing ".0"."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _xlsx_to_text(data):
    """The first sheet of an .xlsx workbook as CSV text."""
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


def _looks_like_email(cell):
    return bool(canonical_email(cell))


def _has_email(cells):
    return any(_looks_like_email(cell) for cell in cells)


def _clean_name(value):
    return " ".join((value or "").split())[:MAX_NAME_LENGTH]


def parse_contacts(text):
    """
    Parse CSV or pasted text into contacts.

    The header row is optional. With a header, the email column is
    `email`/`e-mail`/`mail` and the name column `name`; without one, the
    first column is the email and the second the name. Returns
    `{"rows": [(email, name), ...], "invalid": [...], "invalid_total": n,
    "duplicates": n, "total_rows": n}` where `rows` holds each valid
    address once (the first occurrence wins).
    """
    text = (text or "").strip("﻿\r\n ")
    if not text.strip():
        raise ValidationError("Add a file or paste some email addresses.")
    sample = text[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    records = list(csv.reader(io.StringIO(text), dialect))

    email_idx, name_idx, first_data, has_header = 0, 1, 0, False
    first = [cell.strip() for cell in records[0]] if records else []
    if first and not _has_email(first):
        lowered = [cell.lower() for cell in first]
        email_cols = [i for i, c in enumerate(lowered) if c in EMAIL_HEADERS]
        if not email_cols:
            raise ValidationError(
                "The first row looks like a header but has no email "
                "column. Name it 'email'.")
        email_idx = email_cols[0]
        named = [i for i, c in enumerate(lowered) if c in NAME_HEADERS]
        name_idx = named[0] if named else None
        first_data = 1
        has_header = True

    rows, seen = [], set()
    invalid, invalid_total, duplicates, total = [], 0, 0, 0
    for number, record in enumerate(records, start=1):
        if number <= first_data:
            continue
        cells = [cell.strip() for cell in record]
        if not any(cells):
            continue
        if not has_header and sum(map(_looks_like_email, cells)) > 1:
            # Several addresses on one line (a comma-separated paste, or a
            # row copied from a spreadsheet): each is its own contact,
            # never a "name".
            entries = [(c, "") for c in cells if c]
        else:
            raw = cells[email_idx] if email_idx < len(cells) else ""
            name = ""
            if name_idx is not None and name_idx < len(cells):
                name = _clean_name(cells[name_idx])
            entries = [(raw, name)]
        for raw, name in entries:
            total += 1
            email = canonical_email(raw)
            if not email:
                invalid_total += 1
                if len(invalid) < SAMPLE_INVALID:
                    invalid.append({
                        "row": number, "value": raw[:80],
                        "reason": "Not a valid email address.",
                    })
                continue
            if email in seen:
                duplicates += 1
                continue
            seen.add(email)
            rows.append((email, name))
    return {
        "rows": rows,
        "invalid": invalid,
        "invalid_total": invalid_total,
        "duplicates": duplicates,
        "total_rows": total,
    }


# --- analysis -----------------------------------------------------------

def _customer_emails():
    return set(
        CustomerProfile.objects.filter(is_active=True)
        .exclude(user__email="")
        .values_list("user__email", flat=True)
        .iterator(chunk_size=1000)
    )


def do_not_email_addresses():
    return set(EmailDoNotMessage.objects.values_list("email", flat=True))


def analyze_import(parsed, contact_list=None):
    """
    What an import would do, without saving anything. Addresses on the
    do-not-email list are skipped; addresses already in the list (when
    appending) are not added twice; addresses of existing customers are
    kept (the customer wins when a campaign is sent).
    """
    emails = [email for email, _ in parsed["rows"]]
    blocked = do_not_email_addresses() & set(emails)
    existing = set()
    if contact_list is not None:
        existing = set(EmailContact.objects.filter(
            contact_list=contact_list, email__in=emails
        ).values_list("email", flat=True))
    new = [(e, n) for e, n in parsed["rows"]
           if e not in blocked and e not in existing]
    customers = _customer_emails() & {e for e, _ in new}
    return {
        "total_rows": parsed["total_rows"],
        "valid": len(parsed["rows"]),
        "to_add": len(new),
        "duplicates_in_file": parsed["duplicates"],
        "already_in_list": len(existing),
        "do_not_message": len(blocked),
        "already_customers": len(customers),
        "invalid": parsed["invalid_total"],
        "invalid_rows": parsed["invalid"],
        "samples": [{"email": e, "name": n} for e, n in new[:5]],
        "_new": new,
    }


def import_preview(text, contact_list=None):
    """The preview shown before confirming an import."""
    report = analyze_import(parse_contacts(text), contact_list)
    report.pop("_new")
    return report


# --- saving -------------------------------------------------------------

def _require_consent(consent_confirmed):
    if consent_confirmed is not True:
        raise ValidationError({"consent_confirmed": [CONSENT_MESSAGE]})


def _insert(contact_list, new):
    for start in range(0, len(new), BULK_CHUNK):
        EmailContact.objects.bulk_create(
            [EmailContact(contact_list=contact_list, email=e, name=n)
             for e, n in new[start:start + BULK_CHUNK]],
            ignore_conflicts=True)


@transaction.atomic
def create_contact_list(name, source, consent_confirmed, text, user):
    """Create a list from an import. Returns `(list, report)`."""
    _require_consent(consent_confirmed)
    report = analyze_import(parse_contacts(text))
    new = report.pop("_new")
    if not new:
        raise ValidationError(
            {"file": ["No valid email addresses to import."]})
    contact_list = EmailContactList.objects.create(
        name=name, source=source, consent_confirmed=True,
        created_by=user, updated_by=user)
    _insert(contact_list, new)
    return contact_list, report


@transaction.atomic
def append_contacts(contact_list, consent_confirmed, text, user):
    """Add an import to a list. Returns the report."""
    _require_consent(consent_confirmed)
    locked = EmailContactList.objects.select_for_update().get(
        pk=contact_list.pk, is_active=True)
    report = analyze_import(parse_contacts(text), locked)
    new = report.pop("_new")
    if not new:
        raise ValidationError(
            {"file": ["No new valid email addresses to add."]})
    _insert(locked, new)
    locked.updated_by = user
    locked.save(update_fields=["updated_by", "updated_at"])
    return report


@transaction.atomic
def delete_contact_list(contact_list, user):
    """
    Delete a list and its contacts. Refused while a draft, scheduled or
    sending campaign uses it. Sent history is unaffected: recipients keep
    their own copy of the address and name.
    """
    locked = EmailContactList.objects.select_for_update().get(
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


# --- do-not-message -------------------------------------------------------

def add_do_not_email(email, note, user):
    """Put an address on the do-not-email list."""
    canonical = canonical_email(email)
    if not canonical:
        raise ValidationError(
            {"email": ["Enter a valid email address."]})
    if EmailDoNotMessage.objects.filter(email=canonical).exists():
        raise ValidationError(
            {"email": ["This address is already on the list."]})
    return EmailDoNotMessage.objects.create(
        email=canonical, note=(note or "").strip()[:200], created_by=user)
