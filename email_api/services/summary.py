# email_api/services/summary.py
"""Summary-card figures for the admin email-campaigns feature."""
from customer_api.models import CustomerProfile

from email_api.models import EmailDoNotMessage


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
