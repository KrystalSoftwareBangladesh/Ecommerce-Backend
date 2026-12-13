# customer_api/services/sms_preferences.py
"""Promotional SMS opt-out (issue #702)."""
from django.utils import timezone

from customer_api.models.customer import SmsMarketingChangedBy


def set_sms_marketing_opt_out(profile, opt_out, changed_by):
    """
    Opt the customer out of (True) or back into (False) promotional SMS and
    record when and by whom (`CUSTOMER` or `STAFF`). Setting the value it
    already has changes nothing. Returns True when something changed.
    """
    if changed_by not in SmsMarketingChangedBy.values:
        raise ValueError(f"Unknown changed_by: {changed_by!r}")
    opt_out = bool(opt_out)
    if profile.sms_marketing_opt_out == opt_out:
        return False
    profile.sms_marketing_opt_out = opt_out
    profile.sms_marketing_changed_at = timezone.now()
    profile.sms_marketing_changed_by = changed_by
    profile.save(update_fields=[
        "sms_marketing_opt_out", "sms_marketing_changed_at",
        "sms_marketing_changed_by", "updated_at",
    ])
    return True
