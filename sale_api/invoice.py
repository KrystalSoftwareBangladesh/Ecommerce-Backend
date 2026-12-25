# sale_api/invoice.py
"""Invoice / order summary PDF for a sale.

Pure rendering: takes a Sale and returns PDF bytes. Which orders a caller
may fetch is decided by the views, never here. Only customer-safe data is
printed (no notes, accounting data, idempotency fields or internal ids).
"""
from io import BytesIO
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from sale_api.models import SaleStatus

# A pending or cancelled order never became a sale, so it is printed as an
# order summary. Every other status is an invoice (a returned order stays
# an invoice; its status is printed on the document).
ORDER_SUMMARY_STATUSES = frozenset({
    SaleStatus.PENDING,
    SaleStatus.CANCELLED,
})

TITLE_INVOICE = 'Invoice'
TITLE_ORDER_SUMMARY = 'Order Summary'


def get_invoice_title(status):
    if status in ORDER_SUMMARY_STATUSES:
        return TITLE_ORDER_SUMMARY
    return TITLE_INVOICE


def get_invoice_filename(sale):
    name = sale.invoice_number or f'order-{sale.pk}'
    safe = ''.join(c if c.isalnum() or c in '-_' else '-' for c in name)
    return f'{safe}.pdf'


def _money(value):
    return f'{settings.STORE_CURRENCY} {value:,.2f}'


def _p(text, style):
    return Paragraph(escape(str(text)).replace('\n', '<br/>'), style)


def _address_lines(snapshot):
    if not snapshot:
        return []
    name = ' '.join(
        part for part in (
            snapshot.get('first_name'), snapshot.get('last_name')
        ) if part
    )
    city_line = ' '.join(
        part for part in (
            ', '.join(
                p for p in (snapshot.get('city'), snapshot.get('state')) if p
            ),
            snapshot.get('postcode'),
        ) if part
    )
    lines = [
        name,
        snapshot.get('company'),
        snapshot.get('address_1'),
        snapshot.get('address_2'),
        city_line,
        snapshot.get('country'),
    ]
    phone = snapshot.get('phone')
    if phone:
        lines.append(f'Phone: {phone}')
    return [line for line in lines if line]


def _customer_name(sale):
    user = sale.customer.user
    full = f'{user.first_name} {user.last_name}'.strip()
    return full or user.username


def _item_name(item):
    variant = item.product_variant
    name = variant.product.name
    detail = ' / '.join(
        part for part in (variant.name, variant.color, variant.size) if part
    )
    return f'{name} ({detail})' if detail else name


def _styles():
    base = getSampleStyleSheet()['Normal']
    return {
        'body': ParagraphStyle('body', parent=base, fontSize=9, leading=12),
        'small': ParagraphStyle(
            'small', parent=base, fontSize=8, leading=10,
            textColor=colors.grey,
        ),
        'bold': ParagraphStyle(
            'bold', parent=base, fontSize=9, leading=12,
            fontName='Helvetica-Bold',
        ),
        'title': ParagraphStyle(
            'title', parent=base, fontSize=20, leading=24,
            fontName='Helvetica-Bold', alignment=2,
        ),
        'right': ParagraphStyle(
            'right', parent=base, fontSize=9, leading=12, alignment=2,
        ),
        'company': ParagraphStyle(
            'company', parent=base, fontSize=13, leading=16,
            fontName='Helvetica-Bold',
        ),
    }


def _seller_block(st):
    parts = []
    logo_path = settings.INVOICE_LOGO_PATH
    if logo_path:
        try:
            logo = Image(logo_path)
            ratio = logo.imageWidth / float(logo.imageHeight)
            logo.drawHeight = 14 * mm
            logo.drawWidth = 14 * mm * ratio
            logo.hAlign = 'LEFT'
            parts.append(logo)
        except Exception:
            # A missing or unreadable logo never blocks an invoice.
            pass
    parts.append(_p(settings.INVOICE_COMPANY_NAME, st['company']))
    for value in (
        settings.INVOICE_ADDRESS,
        settings.INVOICE_PHONE,
        settings.INVOICE_EMAIL,
    ):
        if value:
            parts.append(_p(value, st['body']))
    if settings.INVOICE_TAX_ID:
        parts.append(_p(
            f'{settings.INVOICE_TAX_ID_LABEL}: {settings.INVOICE_TAX_ID}',
            st['body'],
        ))
    return parts


def _meta_block(sale, st):
    payment = (
        sale.payment_method.name if sale.payment_method_id else 'Not set'
    )
    shipping = (sale.shipping_method_snapshot or {}).get('name')
    rows = [
        ('Number', sale.invoice_number or f'#{sale.pk}'),
        ('Date', sale.sale_date.strftime('%d %b %Y')),
        ('Status', sale.get_status_display()),
        ('Payment status', sale.get_payment_status_display()),
        ('Payment method', payment),
    ]
    if shipping:
        rows.append(('Shipping method', shipping))
    return [
        _p(get_invoice_title(sale.status), st['title']),
        Spacer(1, 3 * mm),
        Table(
            [[_p(k, st['small']), _p(v, st['right'])] for k, v in rows],
            colWidths=[30 * mm, 50 * mm],
        ),
    ]


def _party_table(sale, st):
    shipping_lines = _address_lines(sale.shipping_address_snapshot)
    billing_lines = _address_lines(sale.billing_address_snapshot)
    customer = _customer_name(sale)
    if billing_lines:
        bill = billing_lines
    elif shipping_lines:
        bill = ['Same as shipping address']
    else:
        bill = [customer]
    ship = shipping_lines or [customer]
    table = Table(
        [
            [_p('Bill to', st['small']), _p('Ship to', st['small'])],
            [_p('\n'.join(bill), st['body']),
             _p('\n'.join(ship), st['body'])],
        ],
        colWidths=[90 * mm, 90 * mm],
    )
    table.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP')]))
    return table


def _items_table(sale, st):
    header = ['Item', 'SKU', 'Qty', 'Unit price', 'Total']
    data = [[_p(h, st['bold']) for h in header]]
    for item in sale.items.all():
        data.append([
            _p(_item_name(item), st['body']),
            _p(item.product_variant.sku, st['body']),
            _p(item.quantity, st['right']),
            _p(_money(item.unit_price), st['right']),
            _p(_money(item.line_total), st['right']),
        ])
    table = Table(
        data,
        colWidths=[78 * mm, 30 * mm, 12 * mm, 30 * mm, 30 * mm],
        repeatRows=1,
    )
    table.setStyle(TableStyle([
        ('LINEBELOW', (0, 0), (-1, 0), 0.8, colors.black),
        ('LINEBELOW', (0, 1), (-1, -1), 0.25, colors.lightgrey),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    return table


def _totals_table(sale, st):
    rows = [
        ('Subtotal', sale.subtotal_amount),
        ('Shipping', sale.shipping_amount),
        ('Discount', -sale.discount_amount),
        ('Tax', sale.tax_amount),
    ]
    data = [
        [_p(label, st['body']), _p(_money(value), st['right'])]
        for label, value in rows
    ]
    data.append([
        _p('Grand total', st['bold']),
        _p(_money(sale.total_amount), st['bold']),
    ])
    table = Table(data, colWidths=[40 * mm, 35 * mm], hAlign='RIGHT')
    table.setStyle(TableStyle([
        ('LINEABOVE', (0, -1), (-1, -1), 0.8, colors.black),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
    ]))
    return table


def build_invoice_pdf(sale):
    """Return the invoice (or order summary) of `sale` as PDF bytes.

    `sale` should come with `customer__user`, `payment_method` and
    `items__product_variant__product` loaded.
    """
    st = _styles()
    buffer = BytesIO()
    title = f'{get_invoice_title(sale.status)} {sale.invoice_number or ""}'
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, title=title.strip(),
        leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=15 * mm, bottomMargin=18 * mm,
    )
    header = Table(
        [[_seller_block(st), _meta_block(sale, st)]],
        colWidths=[100 * mm, 80 * mm],
    )
    header.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP')]))

    story = [
        header, Spacer(1, 8 * mm),
        _party_table(sale, st), Spacer(1, 8 * mm),
        _items_table(sale, st), Spacer(1, 5 * mm),
        _totals_table(sale, st),
    ]
    if settings.INVOICE_FOOTER_NOTE:
        story += [
            Spacer(1, 12 * mm),
            _p(settings.INVOICE_FOOTER_NOTE, st['small']),
        ]

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.grey)
        canvas.drawRightString(
            A4[0] - 15 * mm, 10 * mm, f'Page {document.page}',
        )
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
