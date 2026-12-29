# sale_api/invoice.py
"""Invoice / order summary PDF for a sale.

Pure rendering: takes a Sale and returns PDF bytes. Which orders a caller
may fetch is decided by the views, never here. Only customer-safe data is
printed (no notes, accounting data, idempotency fields or internal ids).

Text is shaped (fpdf2 + uharfbuzz) and set in Noto Sans, with Noto Sans
Bengali as the fallback for characters the Latin font lacks, so Bengali
names, addresses and product names print correctly.
"""
from pathlib import Path

from django.conf import settings
from fpdf import FPDF
from fpdf.enums import Align, XPos, YPos

from meta_api.services import get_company_profile
from sale_api.models import SaleStatus

FONTS_DIR = Path(__file__).resolve().parent / 'fonts'
FONT = 'NotoSans'
FALLBACK_FONT = 'NotoSansBengali'

# A pending or cancelled order never became a sale, so it is printed as an
# order summary. Every other status is an invoice (a returned order stays
# an invoice; its status is printed on the document).
ORDER_SUMMARY_STATUSES = frozenset({
    SaleStatus.PENDING,
    SaleStatus.CANCELLED,
})

TITLE_INVOICE = 'Invoice'
TITLE_ORDER_SUMMARY = 'Order Summary'

MARGIN = 15
PAGE_WIDTH = 210
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
GREY = (110, 110, 110)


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


class _InvoicePDF(FPDF):
    def __init__(self):
        super().__init__(format='A4', unit='mm')
        self.set_margins(MARGIN, MARGIN, MARGIN)
        self.set_auto_page_break(True, margin=18)
        for style, suffix in (('', 'Regular'), ('B', 'Bold')):
            self.add_font(
                FONT, style, str(FONTS_DIR / f'NotoSans-{suffix}.ttf'))
            self.add_font(
                FALLBACK_FONT, style,
                str(FONTS_DIR / f'NotoSansBengali-{suffix}.ttf'))
        self.set_fallback_fonts([FALLBACK_FONT])
        self.set_text_shaping(True)
        self.set_font(FONT, size=9)

    def footer(self):
        self.set_y(-12)
        self.set_font(FONT, size=8)
        self.set_text_color(*GREY)
        self.cell(0, 5, f'Page {self.page_no()}', align=Align.R)
        self.set_text_color(0, 0, 0)

    def text_block(self, text, width, *, size=9, bold=False, grey=False,
                   align=Align.L, line_height=4.6):
        self.set_font(FONT, 'B' if bold else '', size)
        self.set_text_color(*(GREY if grey else (0, 0, 0)))
        self.multi_cell(
            width, line_height, text, align=align,
            new_x=XPos.LEFT, new_y=YPos.NEXT,
        )
        self.set_text_color(0, 0, 0)


def _company_block(pdf, company, top, left_width=100):
    """Logo, company name and contact lines at the top left. Returns the
    y position below the block. Shared with the packing slip."""
    logo_path = company.logo_path
    if logo_path:
        try:
            pdf.image(logo_path, x=MARGIN, y=top, h=14)
            pdf.set_y(top + 16)
        except Exception:
            # A missing or unreadable logo never blocks a document.
            pdf.set_y(top)
    pdf.set_x(MARGIN)
    pdf.text_block(
        company.name, left_width, size=13, bold=True,
        line_height=6)
    for value in (
        company.address,
        company.phone,
        company.email,
    ):
        if value:
            pdf.text_block(value, left_width)
    if company.tax_id:
        pdf.text_block(
            f'{company.tax_id_label}: {company.tax_id}',
            left_width)
    return pdf.get_y()


def _header(pdf, sale, company):
    top = pdf.get_y()
    left_width = 100
    left_bottom = _company_block(pdf, company, top, left_width)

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

    right_x = MARGIN + left_width + 5
    right_width = PAGE_WIDTH - MARGIN - right_x
    pdf.set_xy(right_x, top)
    pdf.set_font(FONT, 'B', 20)
    pdf.cell(
        right_width, 10, get_invoice_title(sale.status), align=Align.R,
        new_x=XPos.LEFT, new_y=YPos.NEXT)
    pdf.ln(1)
    label_width = 30
    for label, value in rows:
        pdf.set_x(right_x)
        pdf.set_font(FONT, size=8)
        pdf.set_text_color(*GREY)
        pdf.cell(label_width, 5, label)
        pdf.set_text_color(0, 0, 0)
        pdf.set_font(FONT, size=9)
        pdf.cell(right_width - label_width, 5, str(value), align=Align.R,
                 new_x=XPos.LEFT, new_y=YPos.NEXT)
    pdf.set_y(max(left_bottom, pdf.get_y()) + 8)


def _parties(pdf, sale):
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

    top = pdf.get_y()
    half = CONTENT_WIDTH / 2
    bottoms = []
    for index, (label, lines) in enumerate(
        (('Bill to', bill), ('Ship to', ship))
    ):
        pdf.set_xy(MARGIN + index * half, top)
        pdf.text_block(label, half - 5, size=8, grey=True)
        pdf.set_x(MARGIN + index * half)
        pdf.text_block('\n'.join(lines), half - 5)
        bottoms.append(pdf.get_y())
    pdf.set_xy(MARGIN, max(bottoms) + 8)


def _items(pdf, sale):
    widths = (76, 32, 12, 30, 30)
    pdf.set_font(FONT, size=9)
    with pdf.table(
        col_widths=widths,
        width=CONTENT_WIDTH,
        text_align=('LEFT', 'LEFT', 'RIGHT', 'RIGHT', 'RIGHT'),
        borders_layout='HORIZONTAL_LINES',
        line_height=5,
        padding=1.2,
        headings_style=_heading_style(),
    ) as table:
        header = table.row()
        for title in ('Item', 'SKU', 'Qty', 'Unit price', 'Total'):
            header.cell(title)
        for item in sale.items.all():
            row = table.row()
            row.cell(_invoice_item_name(item))
            row.cell(item.product_variant.sku)
            row.cell(str(item.quantity))
            row.cell(_unit_price_text(item))
            row.cell(_money(item.line_total))
    pdf.ln(4)


def _invoice_item_name(item):
    """The item name, with the campaign it was sold under (if any)."""
    name = _item_name(item)
    if item.campaign_name:
        name += f'\nCampaign: {item.campaign_name}'
    return name


def _item_saving(item):
    """What the customer saved on one line through a product discount."""
    original = item.original_unit_price
    if original is None or original <= item.unit_price:
        return 0
    return (original - item.unit_price) * item.quantity


def _unit_price_text(item):
    text = _money(item.unit_price)
    if _item_saving(item):
        text += f'\n(was {_money(item.original_unit_price)})'
    return text


def _heading_style():
    from fpdf.fonts import FontFace
    return FontFace(emphasis='BOLD')


def _totals(pdf, sale):
    rows = [
        ('Subtotal', sale.subtotal_amount),
        ('Shipping', sale.shipping_amount),
        ('Discount', -sale.discount_amount),
        ('Tax', sale.tax_amount),
    ]
    label_width, value_width = 40, 35
    x = PAGE_WIDTH - MARGIN - label_width - value_width
    if pdf.get_y() > 297 - 18 - 40:
        pdf.add_page()
    for label, value in rows:
        pdf.set_x(x)
        pdf.set_font(FONT, size=9)
        pdf.cell(label_width, 5.5, label)
        pdf.cell(value_width, 5.5, _money(value), align=Align.R,
                 new_x=XPos.LEFT, new_y=YPos.NEXT)
    pdf.set_x(x)
    pdf.set_draw_color(0, 0, 0)
    pdf.line(x, pdf.get_y() + 0.5, x + label_width + value_width,
             pdf.get_y() + 0.5)
    pdf.ln(1.5)
    pdf.set_x(x)
    pdf.set_font(FONT, 'B', 9)
    pdf.cell(label_width, 6, 'Grand total')
    pdf.cell(value_width, 6, _money(sale.total_amount), align=Align.R,
             new_x=XPos.LEFT, new_y=YPos.NEXT)
    saved = sum(_item_saving(item) for item in sale.items.all())
    if saved:
        # Information only: the totals above already use the paid prices.
        pdf.set_x(x)
        pdf.set_font(FONT, size=8)
        pdf.cell(label_width, 5.5, 'You saved')
        pdf.cell(value_width, 5.5, _money(saved), align=Align.R,
                 new_x=XPos.LEFT, new_y=YPos.NEXT)


def build_invoice_pdf(sale):
    """Return the invoice (or order summary) of `sale` as PDF bytes.

    `sale` should come with `customer__user`, `payment_method` and
    `items__product_variant__product` loaded.
    """
    pdf = _InvoicePDF()
    title = f'{get_invoice_title(sale.status)} {sale.invoice_number or ""}'
    pdf.set_title(title.strip())
    pdf.add_page()
    company = get_company_profile()
    _header(pdf, sale, company)
    _parties(pdf, sale)
    _items(pdf, sale)
    _totals(pdf, sale)
    if company.invoice_footer_note:
        pdf.ln(10)
        pdf.set_x(MARGIN)
        pdf.text_block(
            company.invoice_footer_note, CONTENT_WIDTH, size=8, grey=True)
    return bytes(pdf.output())
