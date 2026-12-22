# sale_api/services.py
from datetime import timedelta
from decimal import Decimal

from account_api.models import AccountType, ChartOfAccount
from django.conf import settings
from django.db import transaction
from django.db.models import F, Sum
from django.core.exceptions import ValidationError
from django.utils import timezone

from email_api.constants import EmailType
from email_api.services.order_notification import (
    describe_staff_actor,
    schedule_order_notifications,
)

from .models import (
    Sale,
    SaleItem,
    SaleStatus,
    PaymentStatus,
    get_next_sale_statuses,
)
from category_api.models import Category
from inventory_api.models import InventoryMovement, MovementType, ReferenceType
from inventory_api.services.reservation import (
    consume_reservations,
    get_available_stock,
    is_stock_tracked,
    release_reservations,
)
from product_api.models import ProductVariant
from transaction_api.models import (
    AccountingTransactionLine,
    TransactionType,
)
from transaction_api.services import create_transaction, post_transaction


SALES_REVENUE_ACCOUNT_NAME = 'Sales Revenue'
SALES_REVENUE_ACCOUNT_DESCRIPTION = (
    'System-managed revenue account used when recording sales.'
)

RECENT_ORDERS_LIMIT = 5


def get_or_create_sales_revenue_account(user=None):
    with transaction.atomic():
        account = ChartOfAccount.objects.select_for_update().filter(
            name=SALES_REVENUE_ACCOUNT_NAME,
            account_type=AccountType.REVENUE,
        ).order_by('id').first()

        if account:
            update_fields = []
            if not account.is_active:
                account.is_active = True
                update_fields.append('is_active')
            if account.deleted_at is not None:
                account.deleted_at = None
                update_fields.append('deleted_at')
            if user and account.updated_by_id != getattr(user, 'id', None):
                account.updated_by = user
                update_fields.append('updated_by')
            if update_fields:
                update_fields.append('updated_at')
                account.save(update_fields=update_fields)
            return account

        return ChartOfAccount.objects.create(
            name=SALES_REVENUE_ACCOUNT_NAME,
            account_type=AccountType.REVENUE,
            description=SALES_REVENUE_ACCOUNT_DESCRIPTION,
            created_by=user,
            updated_by=user,
        )


SHIPPING_REVENUE_ACCOUNT_NAME = 'Shipping Revenue'
SHIPPING_REVENUE_ACCOUNT_DESCRIPTION = (
    'System-managed revenue account used when '
    'recording shipping charges on orders.'
)

ACCOUNTS_RECEIVABLE_ACCOUNT_NAME = (
    'Accounts Receivable'
)
ACCOUNTS_RECEIVABLE_ACCOUNT_DESCRIPTION = (
    'System-managed asset account used for '
    'COD orders pending payment collection.'
)

COD_PAYMENT_METHOD_CODE = 'COD'
COD_PAYMENT_METHOD_NAME = 'Cash on Delivery'


def _get_or_create_account(
    name, account_type, description, user=None
):
    """
    Shared helper for safe account provisioning.

    Looks up by name + account_type.
    - If found and active: reuse it.
    - If found but inactive or soft-deleted: raise
      ValidationError. Do not silently reactivate.
    - If not found: create it.
    Uses select_for_update() for concurrency safety.
    """
    with transaction.atomic():
        account = (
            ChartOfAccount.objects
            .select_for_update()
            .filter(
                name=name,
                account_type=account_type,
            )
            .order_by('id')
            .first()
        )

        if account:
            if not account.is_active:
                raise ValidationError(
                    f"Account '{name}' ({account_type}) "
                    "exists but is inactive. "
                    "Reactivate it or create a new one."
                )
            if account.deleted_at is not None:
                raise ValidationError(
                    f"Account '{name}' ({account_type}) "
                    "exists but is soft-deleted. "
                    "Restore it or create a new one."
                )
            return account

        return ChartOfAccount.objects.create(
            name=name,
            account_type=account_type,
            description=description,
            created_by=user,
            updated_by=user,
        )


def get_or_create_shipping_revenue_account(
    user=None,
):
    return _get_or_create_account(
        name=SHIPPING_REVENUE_ACCOUNT_NAME,
        account_type=AccountType.REVENUE,
        description=SHIPPING_REVENUE_ACCOUNT_DESCRIPTION,
        user=user,
    )


def get_or_create_accounts_receivable_account(
    user=None,
):
    return _get_or_create_account(
        name=ACCOUNTS_RECEIVABLE_ACCOUNT_NAME,
        account_type=AccountType.ASSET,
        description=ACCOUNTS_RECEIVABLE_ACCOUNT_DESCRIPTION,
        user=user,
    )


def get_or_create_cod_payment_method(user=None):
    """
    Return the COD PaymentMethod.

    Raises ValidationError if:
    - No PaymentMethod with code 'COD' exists.
    - The PaymentMethod has no default_account.
    - The default_account is not an active ASSET.
    """
    from .models import PaymentMethod

    pm = PaymentMethod.objects.filter(
        code=COD_PAYMENT_METHOD_CODE,
        is_active=True,
        deleted_at__isnull=True,
    ).first()

    if pm is None:
        raise ValidationError(
            f"Payment method '{COD_PAYMENT_METHOD_CODE}' "
            "is not configured. Please contact support."
        )

    if pm.default_account is None:
        raise ValidationError(
            f"Payment method '{COD_PAYMENT_METHOD_CODE}' "
            "has no default account configured."
        )

    account = pm.default_account
    if (
        not account.is_active
        or account.deleted_at is not None
    ):
        raise ValidationError(
            f"Payment method "
            f"'{COD_PAYMENT_METHOD_CODE}' "
            "references an inactive account."
        )

    if account.account_type != AccountType.ASSET:
        raise ValidationError(
            f"Payment method "
            f"'{COD_PAYMENT_METHOD_CODE}' "
            "must reference an ASSET account."
        )

    return pm


def _is_blank_invoice_number(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _generate_sale_invoice_number(sale):
    prefix = settings.INVOICE_NUMBER_PREFIX
    return (
        f"{prefix}-{sale.sale_date.strftime('%Y%m%d')}-{sale.id:06d}"
    )


def _validate_sale_totals(sale):
    if sale.total_amount <= Decimal('0'):
        raise ValidationError('Sale total amount must be greater than zero.')


def _validate_assignable_sale_account(account):
    if account is None:
        return

    if account.deleted_at is not None or not account.is_active:
        raise ValidationError('The selected sale account is inactive.')

    if account.account_type != AccountType.ASSET:
        raise ValidationError('Sale account must be an asset account.')


def _validate_payment_method(payment_method):
    if payment_method is None:
        return

    if payment_method.deleted_at is not None or not payment_method.is_active:
        raise ValidationError('The selected payment method is inactive.')


def _resolve_sale_account(payment_method, account):
    _validate_payment_method(payment_method)
    _validate_assignable_sale_account(account)

    if payment_method is None:
        return account

    default_account = payment_method.default_account
    if default_account is None:
        if account is not None:
            if not payment_method.allow_account_override:
                raise ValidationError(
                    'This payment method does not allow account override.'
                )
            return account
        raise ValidationError(
            'The selected payment method has no default account.'
        )

    _validate_assignable_sale_account(default_account)

    if account is None:
        return default_account

    if account.pk == default_account.pk:
        return account

    if not payment_method.allow_account_override:
        raise ValidationError(
            'The provided account is not allowed for the selected '
            'payment method.'
        )

    return account


def _validate_sale_account(account):
    if account is None:
        raise ValidationError({
            'account_id': 'An account must be selected before confirmation.'
        })

    if account.deleted_at is not None or not account.is_active:
        raise ValidationError({
            'account_id': 'The selected sale account is inactive.'
        })

    if account.account_type != AccountType.ASSET:
        raise ValidationError({
            'account_id': 'Sale account must be an asset account.'
        })


def _build_sale_reference(sale, suffix=None):
    base_reference = (
        sale.invoice_number
        or f'{settings.INVOICE_NUMBER_PREFIX}-{sale.id}'
    )
    if suffix:
        return f'{base_reference}-{suffix}'[:100]
    return base_reference[:100]


def _build_sale_transaction_lines(sale, revenue_account):
    amount = sale.total_amount
    return [
        {
            'account': sale.account,
            'description': f'Sale receipt for sale #{sale.id}',
            'debit_amount': amount,
            'credit_amount': Decimal('0'),
        },
        {
            'account': revenue_account,
            'description': f'Sales revenue for sale #{sale.id}',
            'debit_amount': Decimal('0'),
            'credit_amount': amount,
        },
    ]


def _create_sale_transaction(user, sale):
    revenue_account = get_or_create_sales_revenue_account(user=user)
    accounting_transaction = create_transaction(
        user,
        {
            'transaction_date': sale.sale_date,
            'transaction_type': TransactionType.SALE,
            'reference': _build_sale_reference(sale),
            'description': (
                f'Sale recorded for customer {sale.customer}.'
            ),
            'lines': _build_sale_transaction_lines(sale, revenue_account),
        },
    )
    return post_transaction(user, accounting_transaction)


def _create_sale_return_transaction(user, sale):
    revenue_account = get_or_create_sales_revenue_account(user=user)
    accounting_transaction = create_transaction(
        user,
        {
            'transaction_date': sale.sale_date,
            'transaction_type': TransactionType.ADJUSTMENT,
            'reference': _build_sale_reference(sale, suffix='RETURN'),
            'description': (
                f'Sale return recorded for customer {sale.customer}.'
            ),
            'lines': [
                {
                    'account': revenue_account,
                    'description': f'Sales return for sale #{sale.id}',
                    'debit_amount': sale.total_amount,
                    'credit_amount': Decimal('0'),
                },
                {
                    'account': sale.account,
                    'description': f'Reversal of receipt for sale #{sale.id}',
                    'debit_amount': Decimal('0'),
                    'credit_amount': sale.total_amount,
                },
            ],
        },
    )
    return post_transaction(user, accounting_transaction)


def _create_storefront_transaction(
    user, sale, receivable, product_revenue
):
    """
    Create accounting transaction for a storefront
    order confirmation.

    Dr Accounts Receivable = subtotal (product)
    Cr Product Revenue      = subtotal
    Dr Accounts Receivable  = shipping
    Cr Shipping Revenue     = shipping

    Does NOT record cash — that happens at COD
    collection.
    """
    shipping_revenue = (
        get_or_create_shipping_revenue_account(
            user=user
        )
    )
    lines = [
        {
            'account': receivable,
            'description': (
                f'Product revenue for sale #{sale.id}'
            ),
            'debit_amount': sale.subtotal_amount,
            'credit_amount': Decimal('0'),
        },
        {
            'account': product_revenue,
            'description': (
                f'Product revenue for sale #{sale.id}'
            ),
            'debit_amount': Decimal('0'),
            'credit_amount': sale.subtotal_amount,
        },
    ]
    if sale.shipping_amount > 0:
        lines.append({
            'account': receivable,
            'description': (
                f'Shipping revenue for sale #{sale.id}'
            ),
            'debit_amount': sale.shipping_amount,
            'credit_amount': Decimal('0'),
        })
        lines.append({
            'account': shipping_revenue,
            'description': (
                f'Shipping revenue for sale #{sale.id}'
            ),
            'debit_amount': Decimal('0'),
            'credit_amount': sale.shipping_amount,
        })

    txn = create_transaction(
        user,
        {
            'transaction_date': sale.sale_date,
            'transaction_type': TransactionType.SALE,
            'reference': _build_sale_reference(sale),
            'description': (
                f'Storefront sale recorded for '
                f'customer {sale.customer}.'
            ),
            'lines': lines,
        },
    )
    return post_transaction(user, txn)


def validate_stock(product_variant, quantity,):
    # Active movements minus active, unexpired storefront
    # reservations, so a POS sale cannot take reserved stock.
    available = get_available_stock(product_variant)
    if available < quantity:
        raise ValidationError(f'Insufficient stock for {product_variant}.')


def create_sale(user, data):
    with transaction.atomic():
        items_data = data.pop('items')
        if not items_data:
            raise ValidationError('At least one item required.')
        if _is_blank_invoice_number(data.get('invoice_number')):
            data['invoice_number'] = None
        data['account'] = _resolve_sale_account(
            data.get('payment_method'),
            data.get('account'),
        )
        sale = Sale(
            **data,
            created_by=user,
            updated_by=user,
            status=SaleStatus.PENDING,
            subtotal_amount=0,
            total_amount=0,
        )
        sale.save()
        if not sale.invoice_number:
            sale.invoice_number = _generate_sale_invoice_number(sale)
            sale.save(update_fields=['invoice_number'])
        subtotal = 0
        variants = set()
        for item_data in items_data:
            var = item_data['product_variant']
            if var in variants:
                raise ValidationError('Duplicate variant.')
            variants.add(var)
            qty = item_data['quantity']
            up = item_data['unit_price']
            lt = qty * up
            subtotal += lt
            item_payload = dict(item_data)
            item_payload.pop('line_total', None)
            SaleItem.objects.create(sale=sale, line_total=lt, **item_payload)
        sale.subtotal_amount = subtotal
        sale.total_amount = subtotal - sale.discount_amount + sale.tax_amount
        sale.save()
        schedule_order_notifications(
            sale.id, EmailType.ORDER_PLACED_NOTIFICATION
        )
        return sale


def update_sale(user, sale, data):
    if sale.status != SaleStatus.PENDING:
        raise ValidationError('Cannot edit sale unless status is pending.')
    with transaction.atomic():
        if 'payment_method' in data or 'account' in data:
            payment_method = data.get('payment_method', sale.payment_method)
            account = data.get('account', sale.account)
            data['account'] = _resolve_sale_account(payment_method, account)
        updatable_fields = [
            'customer', 'payment_method', 'account', 'sale_date', 'channel',
            'discount_amount',
            'tax_amount', 'notes',
        ]
        for field in updatable_fields:
            if field in data:
                setattr(sale, field, data[field])
        sale.updated_by = user
        if 'items' in data:
            sale.items.all().delete()
            subtotal = 0
            variants = set()
            for item_data in data['items']:
                var = item_data['product_variant']
                if var in variants:
                    raise ValidationError('Duplicate variant.')
                variants.add(var)
                qty = item_data['quantity']
                up = item_data['unit_price']
                lt = qty * up
                subtotal += lt
                item_payload = dict(item_data)
                item_payload.pop('line_total', None)
                SaleItem.objects.create(  # noqa: E501
                    sale=sale, line_total=lt, **item_payload
                )
            sale.subtotal_amount = subtotal
        sale.total_amount = sale.subtotal_amount - \
            sale.discount_amount + sale.tax_amount
        sale.save()
        return sale


def _deduct_sale_stock(user, sale):
    # Lock variant rows in primary-key order, as the storefront
    # reservation services do, so concurrent POS confirmations and
    # reservations for the same variant are serialised.
    items = list(sale.items.order_by('product_variant_id'))
    locked_variants = {}
    for item in items:
        pk = item.product_variant_id
        if pk not in locked_variants:
            locked_variants[pk] = (
                ProductVariant.objects.select_for_update().get(pk=pk)
            )

    for item in items:
        variant = locked_variants[item.product_variant_id]
        validate_stock(
            variant,
            item.quantity,
        )
        InventoryMovement.objects.create(
            product_variant=variant,
            quantity=-item.quantity,
            movement_type=MovementType.SALE,
            reference_type=ReferenceType.ORDER,
            reference_id=sale.id,
            created_by=user
        )


def _settle_storefront_stock(user, sale):
    """
    Deduct stock for a storefront order that is being confirmed.

    Items reserved at checkout are settled by consuming their
    reservations (the existing path; an expired or released
    reservation still blocks confirmation). Items that were placed
    without a reservation because their variant had no inventory
    ledger at checkout are handled here:

    - the variant has since gained a ledger (opening stock was
      recorded): stock is checked and deducted like a POS sale, so
      the ledger stays right for the unit this order ships;
    - the variant still has no ledger: nothing is recorded.
    """
    if sale.reservations.exists():
        consume_reservations(sale, user=user)

    reserved_variant_ids = set(
        sale.reservations.values_list(
            'product_variant_id', flat=True
        )
    )
    unreserved_items = [
        item
        for item in sale.items.order_by('product_variant_id')
        if item.product_variant_id not in reserved_variant_ids
    ]
    for item in unreserved_items:
        variant = (
            ProductVariant.objects.select_for_update()
            .get(pk=item.product_variant_id)
        )
        if not is_stock_tracked(variant):
            continue
        validate_stock(variant, item.quantity)
        InventoryMovement.objects.create(
            product_variant=variant,
            quantity=-item.quantity,
            movement_type=MovementType.SALE,
            reference_type=ReferenceType.ORDER,
            reference_id=sale.id,
            created_by=user,
            updated_by=user,
        )


def _restock_returned_sale(user, sale):
    for item in sale.items.all():
        InventoryMovement.objects.create(
            product_variant=item.product_variant,
            quantity=item.quantity,
            movement_type=MovementType.REFUND,
            reference_type=ReferenceType.RETURN,
            reference_id=sale.id,
            created_by=user
        )


def update_sale_status(
    user,
    sale,
    next_status,
    account=None,
    payment_method=None,
):
    with transaction.atomic():
        # Lock the row and check the transition against the
        # committed status, not the caller's possibly stale
        # instance, so concurrent transitions cannot overwrite
        # each other.
        sale = (
            Sale.objects.select_for_update(of=('self',))
            .get(pk=sale.pk)
        )
        if sale.status == next_status:
            return sale

        allowed_statuses = get_next_sale_statuses(sale.status)
        if next_status not in allowed_statuses:
            raise ValidationError(
                f'Cannot change sale status from {sale.status} '
                f'to {next_status}.'
            )

        is_storefront = (
            sale.channel == Sale.SaleChannel.WEBSITE
        )

        if next_status == SaleStatus.CONFIRMED:
            if is_storefront:
                # Storefront confirmation: settle stock
                # (reservations, or untracked items) and
                # use receivable accounting.
                # Confirmation posts subtotal + shipping to
                # receivable and COD collection settles the order
                # total; refuse totals the two cannot agree on.
                if (
                    sale.discount_amount
                    or sale.tax_amount
                    or sale.total_amount
                    != sale.subtotal_amount + sale.shipping_amount
                ):
                    raise ValidationError(
                        "Storefront order total must equal subtotal "
                        "plus shipping; discounts and taxes are not "
                        "supported for storefront orders. Review the "
                        "order before confirming."
                    )
                _settle_storefront_stock(user, sale)

                receivable = (
                    get_or_create_accounts_receivable_account(
                        user=user
                    )
                )
                product_revenue = (
                    get_or_create_sales_revenue_account(
                        user=user
                    )
                )
                sale.accounting_transaction = (
                    _create_storefront_transaction(
                        user,
                        sale,
                        receivable,
                        product_revenue,
                    )
                )
                sale.account = receivable
            else:
                # POS confirmation: existing logic.
                if payment_method is not None:
                    sale.payment_method = payment_method
                resolved_account = (
                    _resolve_sale_account(
                        sale.payment_method,
                        (
                            account
                            if account is not None
                            else sale.account
                        ),
                    )
                )
                sale.account = resolved_account
                _validate_sale_account(sale.account)
                _validate_sale_totals(sale)
                if (
                    sale.accounting_transaction_id
                    is not None
                ):
                    raise ValidationError(
                        'This sale is already linked '
                        'to an accounting transaction.'
                    )
                _deduct_sale_stock(user, sale)
                sale.accounting_transaction = (
                    _create_sale_transaction(
                        user, sale
                    )
                )

        elif next_status == SaleStatus.RETURNED:
            if is_storefront:
                raise ValidationError(
                    'Storefront returns are not '
                    'supported in v1. Please '
                    'contact support.'
                )
            # POS return: existing logic.
            _validate_sale_account(sale.account)
            if sale.accounting_transaction_id is None:
                raise ValidationError(
                    'Confirmed sale is missing its '
                    'accounting transaction link.'
                )
            if sale.return_transaction_id is not None:
                raise ValidationError(
                    'This sale already has a return '
                    'transaction.'
                )
            _restock_returned_sale(user, sale)
            sale.return_transaction = (
                _create_sale_return_transaction(
                    user, sale
                )
            )

        elif next_status == SaleStatus.CANCELLED:
            # Release any active reservations.
            release_reservations(sale, user=user)

        sale.status = next_status
        sale.updated_by = user
        update_fields = [
            'status',
            'updated_by',
            'updated_at',
        ]
        if next_status == SaleStatus.CONFIRMED:
            update_fields.extend([
                'payment_method',
                'account',
                'accounting_transaction',
            ])
        elif next_status == SaleStatus.RETURNED:
            update_fields.append(
                'return_transaction'
            )
        sale.save(update_fields=update_fields)
        if next_status == SaleStatus.CANCELLED:
            schedule_order_notifications(
                sale.id,
                EmailType.ORDER_CANCELLED_NOTIFICATION,
                cancelled_by=describe_staff_actor(user),
            )
        return sale


@transaction.atomic
def mark_cod_payment_collected(user, sale):
    """
    Record COD collection after a website order is delivered.

    Debit the configured COD asset account and credit
    Accounts Receivable. Repeated collection is rejected.
    """
    locked_sale = (
        Sale.objects.select_for_update(of=("self",))
        .select_related("payment_method")
        .get(pk=sale.pk)
    )

    if locked_sale.channel != Sale.SaleChannel.WEBSITE:
        raise ValidationError(
            "Only storefront COD orders can be marked paid here."
        )

    if (
        locked_sale.payment_method is None
        or locked_sale.payment_method.code != COD_PAYMENT_METHOD_CODE
    ):
        raise ValidationError(
            "This order is not a Cash on Delivery order."
        )

    if locked_sale.status != SaleStatus.DELIVERED:
        raise ValidationError(
            "Order must be delivered before payment can be collected."
        )

    if locked_sale.payment_status == PaymentStatus.COLLECTED:
        raise ValidationError(
            "Payment has already been collected."
        )

    cash_account = locked_sale.payment_method.default_account
    if (
        cash_account is None
        or not cash_account.is_active
        or cash_account.deleted_at is not None
        or cash_account.account_type != AccountType.ASSET
    ):
        raise ValidationError(
            "The COD payment method must have an active asset account."
        )

    if locked_sale.accounting_transaction_id is None:
        raise ValidationError(
            "Order has no confirmation accounting entry."
        )

    receivable = get_or_create_accounts_receivable_account(
        user=user
    )
    amount = locked_sale.total_amount
    if amount <= 0:
        raise ValidationError(
            "Order total must be greater than zero."
        )

    # Settle exactly what confirmation put on the receivable, and
    # refuse if that no longer matches the order total.
    posted = AccountingTransactionLine.objects.filter(
        transaction_id=locked_sale.accounting_transaction_id,
        account=receivable,
    ).aggregate(
        debit=Sum("debit_amount"),
        credit=Sum("credit_amount"),
    )
    receivable_due = (
        (posted["debit"] or Decimal("0.00"))
        - (posted["credit"] or Decimal("0.00"))
    )
    if receivable_due != amount:
        raise ValidationError(
            f"Accounts Receivable posted at confirmation "
            f"({receivable_due}) does not match the order total "
            f"({amount}). Review the order before recording payment."
        )

    accounting_transaction = create_transaction(
        user,
        {
            "transaction_date": locked_sale.sale_date,
            "transaction_type": TransactionType.SALE,
            "reference": _build_sale_reference(
                locked_sale, suffix="COD-COLLECTED"
            ),
            "description": (
                f"COD payment collected for sale "
                f"#{locked_sale.id}."
            ),
            "lines": [
                {
                    "account": cash_account,
                    "description": (
                        f"COD collection for sale "
                        f"#{locked_sale.id}"
                    ),
                    "debit_amount": amount,
                    "credit_amount": Decimal("0.00"),
                },
                {
                    "account": receivable,
                    "description": (
                        f"Accounts receivable settled "
                        f"for sale #{locked_sale.id}"
                    ),
                    "debit_amount": Decimal("0.00"),
                    "credit_amount": amount,
                },
            ],
        },
    )
    locked_sale.collection_transaction = post_transaction(
        user, accounting_transaction
    )

    locked_sale.payment_status = PaymentStatus.COLLECTED
    locked_sale.updated_by = user
    locked_sale.save(
        update_fields=[
            "collection_transaction",
            "payment_status",
            "updated_by",
            "updated_at",
        ]
    )
    return locked_sale


def get_recent_orders(limit=RECENT_ORDERS_LIMIT):
    """The ``limit`` most recently placed active sales, newest first.

    Each entry carries the invoice number, the customer's name, the
    ordered products (id, slug, name), the status and the order total.
    """
    sales = (
        Sale.objects.filter(is_active=True)
        .select_related('customer__user')
        .prefetch_related('items__product_variant__product')
        .order_by('-sale_date', '-id')[:limit]
    )

    return [
        {
            'invoice_number': sale.invoice_number,
            'customer_name': sale.customer.user.full_name,
            'items': [
                {
                    'id': item.product_variant.product_id,
                    'slug': item.product_variant.product.slug,
                    'name': item.product_variant.product.name,
                }
                for item in sale.items.all()
            ],
            'status': sale.status,
            'total': sale.total_amount,
        }
        for sale in sales
    ]


def get_sales_by_category(days):
    """Sales amount grouped by top-level product category.

    Covers ``days`` days ending today. CANCELLED and RETURNED sales
    are excluded. A product in several categories is counted in
    each of them; a product with no category is reported as
    "Uncategorized".
    """
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days - 1)

    rows = (
        SaleItem.objects.filter(
            sale__is_active=True,
            sale__sale_date__gte=start_date,
            sale__sale_date__lte=end_date,
        )
        .exclude(
            sale__status__in=[
                SaleStatus.CANCELLED,
                SaleStatus.RETURNED,
            ],
        )
        .order_by()
        .values(cat_id=F('product_variant__product__categories__id'))
        .annotate(
            sales=Sum('line_total'),
            units=Sum('quantity'),
        )
    )

    category_map = {
        row['id']: row
        for row in Category.objects.all().values(
            'id', 'name', 'slug', 'parent_id'
        )
    }

    buckets = {}
    for row in rows:
        category = category_map.get(row['cat_id'])
        root_id = None
        name = 'Uncategorized'
        slug = None
        if category is not None:
            root_id = category['id']
            while category_map[root_id]['parent_id'] is not None:
                root_id = category_map[root_id]['parent_id']
            root = category_map[root_id]
            name = root['name']
            slug = root['slug']
        bucket = buckets.setdefault(root_id, {
            'id': root_id,
            'name': name,
            'slug': slug,
            'sales_amount': Decimal('0.00'),
            'units_sold': 0,
        })
        bucket['sales_amount'] += row['sales'] or Decimal('0.00')
        bucket['units_sold'] += row['units'] or 0

    categories = list(buckets.values())
    categories.sort(
        key=lambda bucket: (-bucket['sales_amount'], bucket['name'])
    )
    total_sales = sum(
        (bucket['sales_amount'] for bucket in categories),
        Decimal('0.00'),
    )

    return {
        'period': {
            'days': days,
            'start_date': start_date,
            'end_date': end_date,
        },
        'total_sales': total_sales,
        'categories': categories,
    }


def get_sales_by_brand(days):
    """Sales amount grouped by product brand.

    Covers ``days`` days ending today. CANCELLED and RETURNED sales
    are excluded. A product belongs to one brand; a product with no
    brand is reported as "Unbranded".
    """
    end_date = timezone.now().date()
    start_date = end_date - timedelta(days=days - 1)

    rows = (
        SaleItem.objects.filter(
            sale__is_active=True,
            sale__sale_date__gte=start_date,
            sale__sale_date__lte=end_date,
        )
        .exclude(
            sale__status__in=[
                SaleStatus.CANCELLED,
                SaleStatus.RETURNED,
            ],
        )
        .order_by()
        .values(
            brand_id=F('product_variant__product__brand_id'),
            brand_name=F('product_variant__product__brand__name'),
            brand_slug=F('product_variant__product__brand__slug'),
        )
        .annotate(
            sales=Sum('line_total'),
            units=Sum('quantity'),
        )
    )

    buckets = {}
    for row in rows:
        bucket = buckets.setdefault(row['brand_id'], {
            'id': row['brand_id'],
            'name': row['brand_name'] or 'Unbranded',
            'slug': row['brand_slug'],
            'sales_amount': Decimal('0.00'),
            'units_sold': 0,
        })
        bucket['sales_amount'] += row['sales'] or Decimal('0.00')
        bucket['units_sold'] += row['units'] or 0

    brands = list(buckets.values())
    brands.sort(
        key=lambda bucket: (-bucket['sales_amount'], bucket['name'])
    )
    total_sales = sum(
        (bucket['sales_amount'] for bucket in brands),
        Decimal('0.00'),
    )

    return {
        'period': {
            'days': days,
            'start_date': start_date,
            'end_date': end_date,
        },
        'total_sales': total_sales,
        'brands': brands,
    }
