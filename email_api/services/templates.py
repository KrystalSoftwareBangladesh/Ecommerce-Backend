# email_api/services/templates.py
"""
Email template rendering (admin email campaigns).

Placeholders: `{first_name}`, `{full_name}` and `{store}` (the store
address, as in the SMS templates). A customer without a name gets
`Customer`. Rendering is a plain substitution, never `str.format` or
Django's `Template()`, so an admin-authored body cannot reach attributes
or execute template tags.
"""
import re
from html import escape as html_escape

from django.conf import settings
from rest_framework.exceptions import ValidationError

NAME_FALLBACK = "Customer"
PLACEHOLDERS = ("first_name", "full_name", "store")
MAX_SUBJECT_LENGTH = 255
MAX_BODY_LENGTH = 50000

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def email_sender_label():
    """The store address shown in a template, same source as the SMS one."""
    base_url = (getattr(settings, "FRONTEND_BASE_URL", "") or "").strip()
    return base_url.rstrip("/") or settings.PROJECT_NAME


def _validate_placeholders(value, field_label):
    unknown = sorted({
        name for name in _PLACEHOLDER.findall(value)
        if name not in PLACEHOLDERS
    })
    if unknown:
        raise ValidationError(
            f"Unknown placeholder in the {field_label}: "
            + ", ".join("{%s}" % name for name in unknown)
            + ". Use "
            + ", ".join("{%s}" % name for name in PLACEHOLDERS) + ".")
    stripped = _PLACEHOLDER.sub("", value)
    if "{" in stripped or "}" in stripped:
        raise ValidationError(
            f"A {{ or }} in the {field_label} is not part of a "
            "placeholder. Use only "
            + ", ".join("{%s}" % name for name in PLACEHOLDERS) + ".")


def validate_template_subject(value):
    if not (value or "").strip():
        raise ValidationError("The subject cannot be empty.")
    if len(value) > MAX_SUBJECT_LENGTH:
        raise ValidationError(
            "The subject is too long (maximum "
            f"{MAX_SUBJECT_LENGTH} characters).")
    _validate_placeholders(value, "subject")
    return value


def validate_template_body(value):
    if not (value or "").strip():
        raise ValidationError("The message cannot be empty.")
    if len(value) > MAX_BODY_LENGTH:
        raise ValidationError(
            f"The message is too long (maximum {MAX_BODY_LENGTH} "
            "characters).")
    _validate_placeholders(value, "message")
    return value


def render_message(text, first_name=None, full_name=None, escape=False):
    """Fill the placeholders in a subject or body string.

    `escape=True` is for an HTML body: the substituted values are
    HTML-escaped, so a name such as `<b>x</b>` shows as text instead of
    becoming markup. The authored text itself is never touched.
    """
    first = (first_name or "").strip() or NAME_FALLBACK
    full = (full_name or "").strip() or NAME_FALLBACK
    values = {
        "first_name": first,
        "full_name": full,
        "store": email_sender_label(),
    }
    if escape:
        values = {key: html_escape(value) for key, value in values.items()}
    return _PLACEHOLDER.sub(
        lambda match: values.get(match.group(1), match.group(0)), text)


def render_for_user(text, user, escape=False):
    """Render for a customer account."""
    return render_message(
        text, first_name=user.first_name, full_name=user.full_name,
        escape=escape)


def one_line(subject):
    """A subject on one line: a name with a line break cannot break the
    header."""
    return " ".join((subject or "").split())
