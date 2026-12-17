# email_api/services/unsubscribe.py
"""
One-click unsubscribe for campaign email (RFC 8058).

A signed token names the address, so no login or database
lookup is needed to render the link; `verify_token` is the only thing
that trusts it. There are two links: a human-readable one a person
clicks (the confirmation page, not built here), and a one-click one a
mail client POSTs to directly without a human in the loop.
"""
import logging

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.urls import reverse

from rest_framework.exceptions import ValidationError

logger = logging.getLogger(__name__)

TOKEN_SALT = "email-marketing-unsubscribe"
# No expiry (issue #792): the token only names an address and does nothing
# else, and an old email's unsubscribe link must keep working.
TOKEN_MAX_AGE = None


def generate_token(email):
    return signing.dumps({"email": email}, salt=TOKEN_SALT)


def verify_token(token):
    """The canonical email the token names, or None if missing or
    invalid."""
    if not token:
        return None
    try:
        data = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None
    return (data.get("email") or "").strip().lower() or None


def unsubscribe_configuration_problem():
    """Why a campaign cannot carry a working unsubscribe link, or ""."""
    if not (getattr(settings, "FRONTEND_BASE_URL", "") or "").strip():
        return (
            "The store web address (FRONTEND_BASE_URL) is not set, so the "
            "unsubscribe link in the email would be broken.")
    return ""


def one_click_warning():
    """A warning when the one-click unsubscribe header cannot be sent."""
    if not (getattr(settings, "API_BASE_URL", "") or "").strip():
        return (
            "API_BASE_URL is not set: emails will have the unsubscribe "
            "link in the footer but not the one-click unsubscribe button "
            "some mail apps show.")
    return ""


def unsubscribe_links(email):
    """
    `(human_url, one_click_url)` for one recipient: the storefront
    confirmation page (FRONTEND_BASE_URL) and the backend's own one-click
    endpoint (API_BASE_URL) a mail client POSTs to directly.

    `one_click_url` is "" when API_BASE_URL is not configured: there is
    no other host to guess, so the caller leaves the List-Unsubscribe
    header off rather than send a dead link.
    """
    token = generate_token(email)
    frontend = (getattr(settings, "FRONTEND_BASE_URL", "") or "").rstrip("/")
    human = f"{frontend}/unsubscribe/?token={token}"
    backend = (getattr(settings, "API_BASE_URL", "") or "").rstrip("/")
    if not backend:
        return human, ""
    one_click = backend + reverse("email-unsubscribe") + f"?token={token}"
    return human, one_click


def unsubscribe_footer_html(human_url):
    return (
        '<hr style="margin-top:24px;border:none;'
        'border-top:1px solid #e5e5e5;">'
        '<p style="font-size:12px;color:#888;margin-top:12px;">'
        f'Don\'t want these emails? <a href="{human_url}">Unsubscribe</a>.'
        '</p>'
    )


def unsubscribe_footer_text(human_url):
    return f"\n\n--\nUnsubscribe: {human_url}"


def unsubscribe(email):
    """
    Apply the unsubscribe for one address: the shared opt-out flag for a
    matching customer account, or a do-not-email entry for anyone else
    (an imported contact, or an address with no account). Idempotent.
    """
    from customer_api.models import CustomerProfile
    from customer_api.models.customer import SmsMarketingChangedBy
    from customer_api.services import set_sms_marketing_opt_out

    from email_api.services.contacts import add_do_not_email

    profile = CustomerProfile.objects.filter(
        user__email__iexact=email).select_related("user").first()
    if profile is not None:
        set_sms_marketing_opt_out(
            profile, True, SmsMarketingChangedBy.CUSTOMER)
        return
    try:
        add_do_not_email(
            email, "Unsubscribed via a campaign email link", None)
    except (ValidationError, DjangoValidationError):
        pass  # Already on the list.
