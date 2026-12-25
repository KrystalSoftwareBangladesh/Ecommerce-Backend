# email_api/services/attachments.py
"""Files attached to an email when it is sent.

Attachments are built at send time from what the log already records,
never stored on the log, so a retry never reuses stale bytes. Building one
must never stop the email itself: a failure is logged and the email goes
out without the file.
"""
import logging

from email_api.constants import EmailType

logger = logging.getLogger(__name__)


def _order_invoice(email_log):
    from sale_api.invoice import build_invoice_pdf, get_invoice_filename
    from sale_api.models import Sale

    sale_id = (email_log.metadata or {}).get("sale_id")
    if not sale_id:
        return []
    sale = (
        Sale.objects.select_related("customer__user", "payment_method")
        .prefetch_related("items__product_variant__product")
        .get(pk=sale_id)
    )
    return [(
        get_invoice_filename(sale),
        build_invoice_pdf(sale),
        "application/pdf",
    )]


# Email type -> builder returning [(filename, content bytes, mimetype)].
ATTACHMENT_BUILDERS = {
    EmailType.ORDER_CONFIRMATION: _order_invoice,
}


def build_attachments(email_log):
    builder = ATTACHMENT_BUILDERS.get(email_log.email_type)
    if builder is None:
        return []
    try:
        return builder(email_log)
    except Exception:
        logger.exception(
            "Could not build the attachment for email log %s; "
            "sending without it.",
            email_log.pk,
        )
        return []
