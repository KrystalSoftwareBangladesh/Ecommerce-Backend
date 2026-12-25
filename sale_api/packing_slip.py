# sale_api/packing_slip.py
"""Packing slip PDF for a sale.

Lists what is physically in the box and where it goes. It carries no
prices, discounts, tax, notes, billing address or accounting data; the
only money printed is the cash to collect on an unpaid Cash on Delivery
order. Pure rendering: which orders a caller may fetch is decided by the
view. Reuses the invoice renderer's PDF base, fonts and helpers.
"""
from fpdf.enums import Align, XPos, YPos

from meta_api.services import get_company_profile
from sale_api.invoice import (
    CONTENT_WIDTH,
    GREY,
    MARGIN,
    PAGE_WIDTH,
    _address_lines,
    _company_block,
    _customer_name,
    _heading_style,
    _InvoicePDF,
    _item_name,
    _money,
)
from sale_api.models import PaymentStatus, SaleStatus

TITLE_PACKING_SLIP = 'Packing Slip'
COD_PAYMENT_METHOD_CODE = 'COD'
# Cash is no longer to be collected on these orders.
NO_COLLECTION_STATUSES = frozenset({
    SaleStatus.CANCELLED,
    SaleStatus.RETURNED,
})


def get_packing_slip_filename(sale):
    name = sale.invoice_number or f'order-{sale.pk}'
    safe = ''.join(c if c.isalnum() or c in '-_' else '-' for c in name)
    return f'{safe}-packing-slip.pdf'


def get_cash_to_collect(sale):
    """The amount the courier collects, or None when nothing is due."""
    if (
        sale.payment_method_id
        and sale.payment_method.code == COD_PAYMENT_METHOD_CODE
        and sale.payment_status == PaymentStatus.UNPAID
        and sale.status not in NO_COLLECTION_STATUSES
    ):
        return sale.total_amount
    return None


def _header(pdf, sale, company):
    top = pdf.get_y()
    left_width = 100
    left_bottom = _company_block(pdf, company, top, left_width)

    shipping = (sale.shipping_method_snapshot or {}).get('name')
    rows = [
        ('Order', sale.invoice_number or f'#{sale.pk}'),
        ('Date', sale.sale_date.strftime('%d %b %Y')),
        ('Status', sale.get_status_display()),
    ]
    if shipping:
        rows.append(('Delivery', shipping))

    right_x = MARGIN + left_width + 5
    right_width = PAGE_WIDTH - MARGIN - right_x
    pdf.set_xy(right_x, top)
    pdf.set_font('NotoSans', 'B', 20)
    pdf.cell(
        right_width, 10, TITLE_PACKING_SLIP, align=Align.R,
        new_x=XPos.LEFT, new_y=YPos.NEXT)
    pdf.ln(1)
    label_width = 25
    for label, value in rows:
        pdf.set_x(right_x)
        pdf.set_font('NotoSans', size=8)
        pdf.set_text_color(*GREY)
        pdf.cell(label_width, 5, label)
        pdf.set_text_color(0, 0, 0)
        pdf.set_font('NotoSans', size=9)
        pdf.cell(right_width - label_width, 5, str(value), align=Align.R,
                 new_x=XPos.LEFT, new_y=YPos.NEXT)
    pdf.set_y(max(left_bottom, pdf.get_y()) + 8)


def _ship_to(pdf, sale):
    lines = _address_lines(sale.shipping_address_snapshot)
    if not lines:
        lines = [_customer_name(sale)]
    if not any(line.startswith('Phone:') for line in lines):
        phone = sale.customer.user.phone
        if phone:
            lines.append(f'Phone: {phone}')
    pdf.set_x(MARGIN)
    pdf.text_block('Ship to', CONTENT_WIDTH, size=8, grey=True)
    pdf.set_x(MARGIN)
    pdf.text_block('\n'.join(lines), CONTENT_WIDTH / 2, size=10)
    pdf.ln(6)


def _cash_to_collect(pdf, amount):
    pdf.set_x(MARGIN)
    pdf.set_font('NotoSans', 'B', 11)
    pdf.set_draw_color(0, 0, 0)
    pdf.cell(
        CONTENT_WIDTH, 10, f'Cash to collect: {_money(amount)}',
        border=1, align=Align.C, new_x=XPos.LEFT, new_y=YPos.NEXT)
    pdf.ln(6)


def _items(pdf, sale):
    items = list(sale.items.all())
    pdf.set_font('NotoSans', size=9)
    with pdf.table(
        col_widths=(110, 36, 14, 20),
        width=CONTENT_WIDTH,
        text_align=('LEFT', 'LEFT', 'RIGHT', 'CENTER'),
        borders_layout='HORIZONTAL_LINES',
        line_height=5,
        padding=1.8,
        headings_style=_heading_style(),
    ) as table:
        header = table.row()
        for title in ('Item', 'SKU', 'Qty', 'Packed'):
            header.cell(title)
        for item in items:
            row = table.row()
            row.cell(_item_name(item))
            row.cell(item.product_variant.sku)
            row.cell(str(item.quantity))
            row.cell('[   ]')
    pdf.ln(3)
    total = sum(item.quantity for item in items)
    pdf.set_x(MARGIN)
    pdf.set_font('NotoSans', 'B', 9)
    pdf.cell(CONTENT_WIDTH, 6, f'Total items: {total}', align=Align.R,
             new_x=XPos.LEFT, new_y=YPos.NEXT)


def build_packing_slip_pdf(sale):
    """Return the packing slip of `sale` as PDF bytes.

    `sale` should come with `customer__user`, `payment_method` and
    `items__product_variant__product` loaded.
    """
    pdf = _InvoicePDF()
    pdf.set_title(f'{TITLE_PACKING_SLIP} {sale.invoice_number or ""}'.strip())
    pdf.add_page()
    _header(pdf, sale, get_company_profile())
    _ship_to(pdf, sale)
    amount = get_cash_to_collect(sale)
    if amount is not None:
        _cash_to_collect(pdf, amount)
    _items(pdf, sale)
    return bytes(pdf.output())
