# sms_api/services/templates.py
"""
SMS template rendering and SMS size (issue #704).

Placeholders: `{first_name}`, `{full_name}` and `{store}` (the store address,
as in the other SMS). A customer without a name gets `Customer`. Rendering
is a plain substitution, never `str.format`, so a body cannot reach
attributes or call anything.
"""
import re

from rest_framework.exceptions import ValidationError

from sms_api.services.sms import sms_sender_label

NAME_FALLBACK = "Customer"
PLACEHOLDERS = ("first_name", "full_name", "store")
MAX_BODY_LENGTH = 1000

_PLACEHOLDER = re.compile(r"\{(\w+)\}")

# GSM 03.38 default alphabet: one character each. The extension table
# costs two (escape + character). Anything else makes the SMS Unicode.
_GSM_BASIC = (
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM_EXTENDED = "\f^{}\\[~]|€"


def validate_template_body(body):
    """Return the body or raise a ValidationError naming the problem."""
    if not (body or "").strip():
        raise ValidationError("The message cannot be empty.")
    if len(body) > MAX_BODY_LENGTH:
        raise ValidationError(
            f"The message is too long (maximum {MAX_BODY_LENGTH} "
            "characters).")
    unknown = sorted({
        name for name in _PLACEHOLDER.findall(body)
        if name not in PLACEHOLDERS
    })
    if unknown:
        raise ValidationError(
            "Unknown placeholder: "
            + ", ".join("{%s}" % name for name in unknown)
            + ". Use "
            + ", ".join("{%s}" % name for name in PLACEHOLDERS) + ".")
    if "{" in _PLACEHOLDER.sub("", body) or "}" in _PLACEHOLDER.sub("", body):
        raise ValidationError(
            "A { or } is not part of a placeholder. Use only "
            + ", ".join("{%s}" % name for name in PLACEHOLDERS) + ".")
    return body


def render_message(body, first_name=None, full_name=None):
    """
    Fill the placeholders. A blank name becomes `Customer`; `{store}` is the
    store address (`sms_sender_label()`).
    """
    first = (first_name or "").strip() or NAME_FALLBACK
    full = (full_name or "").strip() or NAME_FALLBACK
    values = {
        "first_name": first,
        "full_name": full,
        "store": sms_sender_label(),
    }
    return _PLACEHOLDER.sub(
        lambda match: values.get(match.group(1), match.group(0)), body)


def render_for_user(body, user):
    """Render for a customer account."""
    return render_message(
        body, first_name=user.first_name, full_name=user.full_name)


def describe_sms(text):
    """
    How the gateway will count the message: characters, encoding
    (`GSM-7` or `Unicode`) and SMS parts. A long SMS is split into
    linked parts of 153 (GSM-7) or 67 (Unicode) characters; one part
    holds 160 or 70.
    """
    if all(ch in _GSM_BASIC or ch in _GSM_EXTENDED for ch in text):
        encoding = "GSM-7"
        units = sum(2 if ch in _GSM_EXTENDED else 1 for ch in text)
        single, multi = 160, 153
    else:
        encoding = "Unicode"
        # UTF-16 code units: a character outside the BMP counts twice.
        units = len(text.encode("utf-16-le")) // 2
        single, multi = 70, 67
    if units == 0:
        parts = 0
    elif units <= single:
        parts = 1
    else:
        parts = -(-units // multi)
    return {
        "characters": len(text),
        "encoding": encoding,
        "parts": parts,
    }
