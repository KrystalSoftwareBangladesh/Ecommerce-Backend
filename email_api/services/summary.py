# email_api/services/summary.py
"""Summary-card figures for the admin email-campaigns feature."""
from customer_api.models import CustomerProfile

from email_api.models import EmailContact, EmailContactList, EmailDoNotMessage


def contact_list_summary():
    """Imported lists and the addresses in them (soft-deleted excluded)."""
    return {
        "lists": EmailContactList.objects.filter(is_active=True).count(),
        "contacts": EmailContact.objects.filter(
            contact_list__is_active=True).count(),
    }


def do_not_email_summary():
    """
    Blocked addresses and active customers who opted out of promotions.

    The opt-out flag (`CustomerProfile.sms_marketing_opt_out`) is shared
    across SMS and email marketing (one preference, not a channel-specific
    one), so this count is the same figure the SMS do-not-message summary
    reports.
    """
    return {
        "blocked": EmailDoNotMessage.objects.count(),
        "customers_opted_out": CustomerProfile.objects.filter(
            is_active=True, sms_marketing_opt_out=True).count(),
    }
