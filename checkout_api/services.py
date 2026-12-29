import decimal
import hashlib
import json
import logging
from urllib.parse import quote

from django.conf import settings
from django.core.exceptions import (
    ValidationError as DjangoValidationError,
)
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from rest_framework.exceptions import ValidationError

from checkout_api.exceptions import IdempotencyConflict

from EcommerceBackend.core.choices import CartStatus
from EcommerceBackend.core.phone import is_valid_phone, normalize_phone
from email_api.constants import EmailType
from email_api.services.email import EmailService
from email_api.services.order_notification import (
    schedule_order_notifications,
)
from cart_api.models import Cart
from cart_api.services.cart import get_active_cart
from customer_api.models import CustomerAddress
from inventory_api.models import (
    InventoryReservation,
    ReservationStatus,
)
from inventory_api.services.reservation import (
    expire_reservations,
    is_stock_tracked,
    release_reservations,
    reserve_stock,
)
from product_api.services.pricing import (
    effective_price, live_campaign_rows_prefetch, resolve_price,
)
from product_api.services import (
    get_or_create_default_variant,
)
from sale_api.models import (
    PaymentStatus,
    Sale,
    SaleItem,
    SaleStatus,
)
from sale_api.services import (
    get_or_create_cod_payment_method,
)
from shipping_api.models import ShippingRate
from shipping_api.services.shipping import (
    calculate_shipping_charge,
    match_zone,
)


logger = logging.getLogger(__name__)


def _queue_order_email_after_commit(
    sale_id, email_type, extra_context=None
):
    """Queue email without allowing mail failures to undo an order."""
    try:
        sale = (
            Sale.objects.select_related(
                "customer__user",
            )
            .get(pk=sale_id)
        )
        user = sale.customer.user
        recipient = user.email
        if not recipient:
            logger.warning(
                "Skipping order email for sale %s: customer has no email.",
                sale_id,
            )
            return

        invoice_number = (
            sale.invoice_number or f"#{sale.id}"
        )
        base_url = (
            getattr(settings, "FRONTEND_BASE_URL", "")
            or ""
        ).rstrip("/")
        EmailService.queue(
            email_type=email_type,
            recipient=recipient,
            related_user=user,
            metadata={"sale_id": sale.id},
            idempotency_key=(
                f"sale-{sale.id}-{email_type.lower()}"
            ),
            context={
                "customer_name": (
                    getattr(user, "full_name", None)
                    or user.username
                ),
                "invoice_number": invoice_number,
                "total_amount": sale.total_amount,
                "currency": settings.STORE_CURRENCY,
                "orders_url": getattr(
                    settings, "FRONTEND_BASE_URL", ""
                ),
                "track_order_url": (
                    f"{base_url}/track-order/"
                    f"?invoice_number="
                    f"{quote(invoice_number, safe='')}"
                ),
                **(extra_context or {}),
            },
            # Order emails carry no secrets, so the context can be
            # stored and the email resent if dispatch is lost.
            persist_context=True,
        )
    except Exception:
        logger.exception(
            "Could not queue %s email for sale %s.",
            email_type,
            sale_id,
        )


def _validate_cart(user):
    """Return the active cart or raise."""
    cart = get_active_cart(user=user)
    if cart is None:
        raise ValidationError("No active cart found.")
    return cart


def _validate_cart_items(cart):
    """
    Return active cart items with product data.

    Raises if the cart is empty or contains
    inactive/invalid products.
    """
    items = (
        cart.cart_items.filter(is_active=True)
        .select_related("product")
        .prefetch_related(live_campaign_rows_prefetch(prefix="product__"))
        .order_by("created_at")
    )
    if not items.exists():
        raise ValidationError("Cart is empty.")
    return list(items)


def _validate_products(cart_items):
    """
    Validate every product in the cart is active, not
    flagged out of stock, not an upcoming product whose price is
    hidden, and has a valid price.

    Returns a list of error strings. Empty means
    all products are valid.
    """
    errors = []
    for item in cart_items:
        product = item.product
        if not product.is_active:
            errors.append(
                f"Product '{product.name}' is no "
                "longer available."
            )
        elif product.is_out_of_stock:
            errors.append(
                f"Product '{product.name}' is "
                "currently out of stock."
            )
        elif product.is_upcoming:
            errors.append(
                f"Product '{product.name}' is not "
                "available for purchase yet."
            )
        elif (
            product.current_selling_price is None
            or product.current_selling_price <= 0
        ):
            errors.append(
                f"Product '{product.name}' has no "
                "valid price."
            )
    return errors


MISSING_PHONE_MESSAGE = (
    "Add a valid phone number to this shipping address before "
    "placing the order."
)


def _validate_address(user, address_id):
    """
    Validate the shipping address belongs to the
    user and is active.

    Returns the CustomerAddress or raises.
    """
    try:
        address = CustomerAddress.objects.select_related(
            "customer",
            "shipping_zone",
        ).get(
            id=address_id,
            address_type=(
                CustomerAddress.AddressType.SHIPPING
            ),
            is_active=True,
            deleted_at__isnull=True,
        )
    except CustomerAddress.DoesNotExist:
        raise ValidationError(
            "Invalid or inactive shipping address."
        )

    if address.customer.user != user:
        raise ValidationError(
            "Address does not belong to this customer."
        )

    # Every storefront order must be reachable by phone.
    if not is_valid_phone(address.phone):
        raise ValidationError(
            MISSING_PHONE_MESSAGE
        )
    return address


def _validate_billing_address(user, address_id):
    """
    Return the customer's own active BILLING address, or raise.
    `None` means "same as the shipping address".
    """
    if address_id is None:
        return None
    address = CustomerAddress.objects.select_related(
        "customer",
    ).filter(
        id=address_id,
        address_type=CustomerAddress.AddressType.BILLING,
        is_active=True,
        deleted_at__isnull=True,
        customer__user=user,
    ).first()
    if address is None:
        raise ValidationError("Invalid or inactive billing address.")
    return address


def _resolve_shipping(address, method_id, subtotal):
    """
    Match zone, find rate, calculate charge.

    Returns a dict with shipping details or raises
    ValidationError.
    """
    zone = match_zone(
        city=address.city,
        postcode=address.postcode,
        zone=address.shipping_zone,
    )
    if zone is None:
        raise ValidationError(
            "No shipping zone found for this address."
        )

    try:
        rate = ShippingRate.objects.get(
            zone=zone,
            method_id=method_id,
            is_active=True,
            deleted_at__isnull=True,
            method__is_active=True,
            method__deleted_at__isnull=True,
        )
    except ShippingRate.DoesNotExist:
        raise ValidationError(
            "Shipping method is not available for "
            "your area."
        )

    charge = calculate_shipping_charge(
        rate=rate,
        cart_subtotal=subtotal,
    )
    is_free = (
        charge == decimal.Decimal("0.00")
        and rate.base_charge > 0
    )

    return {
        "method_id": rate.method.id,
        "method_name": rate.method.name,
        "method_code": rate.method.code,
        "base_charge": rate.base_charge,
        "shipping_charge": charge,
        "is_free_shipping": is_free,
        "free_shipping_threshold": (
            rate.free_shipping_threshold
        ),
        "zone_name": zone.name,
        "zone_code": zone.code,
    }


def _build_item_lines(cart_items, now=None):
    """
    Build item detail dicts with current backend
    prices (the effective price: a product discount that
    applies at ``now`` is charged).

    Returns (item_dicts, subtotal).
    """
    now = now or timezone.now()
    subtotal = decimal.Decimal("0.00")
    item_dicts = []
    for item in cart_items:
        product = item.product
        unit_price = effective_price(product, now)
        line_total = unit_price * item.quantity
        subtotal += line_total
        item_dicts.append({
            "id": item.id,
            "product_id": product.id,
            "product_name": product.name,
            "quantity": item.quantity,
            "unit_price": unit_price,
            "line_total": line_total,
        })
    return item_dicts, subtotal


def validate_checkout(*, user, shipping_address_id,
                      shipping_method_id, billing_address_id=None):
    """
    Validate the user's checkout and return a
    calculated summary.

    Does NOT create a sale, change cart status, or
    deduct inventory.

    Returns a dict with ``is_valid``, ``cart``,
    ``pricing``, ``shipping``, and ``errors``.
    """
    errors = []
    cart_data = None
    pricing_data = None
    shipping_data = None

    # --- Cart validation ---
    try:
        cart = _validate_cart(user)
    except ValidationError as exc:
        return {
            "is_valid": False,
            "cart": None,
            "pricing": None,
            "shipping": None,
            "errors": [str(exc.detail[0])],
        }

    try:
        cart_items = _validate_cart_items(cart)
    except ValidationError as exc:
        return {
            "is_valid": False,
            "cart": None,
            "pricing": None,
            "shipping": None,
            "errors": [str(exc.detail[0])],
        }

    # --- Product validation ---
    product_errors = _validate_products(cart_items)
    errors.extend(product_errors)

    # If products are invalid, stop — prices are
    # unreliable.
    if errors:
        return {
            "is_valid": False,
            "cart": None,
            "pricing": None,
            "shipping": None,
            "errors": errors,
        }

    # --- Build item lines and subtotal ---
    item_dicts, subtotal = _build_item_lines(
        cart_items
    )

    cart_data = {
        "id": cart.id,
        "items": item_dicts,
    }

    # --- Address validation ---
    try:
        address = _validate_address(
            user, shipping_address_id
        )
        _validate_billing_address(user, billing_address_id)
    except ValidationError as exc:
        return {
            "is_valid": False,
            "cart": cart_data,
            "pricing": None,
            "shipping": None,
            "errors": [str(exc.detail[0])],
        }

    # --- Shipping resolution ---
    try:
        shipping = _resolve_shipping(
            address, shipping_method_id, subtotal
        )
    except ValidationError as exc:
        return {
            "is_valid": False,
            "cart": cart_data,
            "pricing": None,
            "shipping": None,
            "errors": [str(exc.detail[0])],
        }

    # --- Calculate totals ---
    discount_total = decimal.Decimal("0.00")
    tax_total = decimal.Decimal("0.00")
    grand_total = (
        subtotal - discount_total
        + tax_total + shipping["shipping_charge"]
    )

    pricing_data = {
        "subtotal": subtotal,
        "shipping_charge": shipping["shipping_charge"],
        "discount_total": discount_total,
        "tax_total": tax_total,
        "grand_total": grand_total,
    }

    shipping_data = {
        "address_id": address.id,
        "method_id": shipping["method_id"],
        "method_name": shipping["method_name"],
        "method_code": shipping["method_code"],
        "zone_name": shipping["zone_name"],
        "zone_code": shipping["zone_code"],
        "base_charge": shipping["base_charge"],
        "is_free_shipping": (
            shipping["is_free_shipping"]
        ),
        "free_shipping_threshold": (
            shipping["free_shipping_threshold"]
        ),
    }

    return {
        "is_valid": True,
        "cart": cart_data,
        "pricing": pricing_data,
        "shipping": shipping_data,
        "errors": [],
    }


# ── Order creation and cancellation ──────────


def _build_fingerprint(
    shipping_address_id,
    shipping_method_id,
    notes,
    billing_address_id=None,
):
    """
    Build a canonical SHA-256 fingerprint of the
    meaningful request inputs.

    The fingerprint is deterministic: the same
    inputs always produce the same hash.
    """
    inputs = {
        'shipping_address_id': (
            shipping_address_id
        ),
        'shipping_method_id': (
            shipping_method_id
        ),
        'notes': (notes or '').strip(),
    }
    # Only when given, so a request without a billing address keeps
    # the fingerprint it had before billing addresses existed.
    if billing_address_id is not None:
        inputs['billing_address_id'] = billing_address_id
    canonical = json.dumps(
        inputs,
        sort_keys=True,
        separators=(',', ':'),
    )
    return hashlib.sha256(
        canonical.encode()
    ).hexdigest()


def _resolve_variant(product):
    """
    Resolve a product to exactly one eligible
    active variant.

    A product with no active variant gets a
    default one created (``P-<product id>``) so
    it can be sold; see
    ``product_api.services.get_or_create_default_variant``.

    Returns the ProductVariant or raises
    ValidationError when the product has several
    active variants and the customer must pick one.
    """
    active_variants = (
        product.variants.filter(
            is_active=True,
            deleted_at__isnull=True,
        )
    )
    count = active_variants.count()
    if count == 0:
        return get_or_create_default_variant(
            product=product
        )
    if count == 1:
        return active_variants.first()
    raise ValidationError(
        f"Product '{product.name}' has multiple "
        "variants. Please select one."
    )


def _snapshot_address(address):
    """
    Return a JSON-safe dict of the address fields
    for persistence on the Sale.
    """
    return {
        'first_name': address.first_name,
        'last_name': address.last_name,
        'company': address.company,
        'address_1': address.address_1,
        'address_2': address.address_2,
        'city': address.city,
        'state': address.state,
        'postcode': address.postcode,
        'country': address.country,
        'phone': normalize_phone(address.phone),
    }


def _find_idempotent_order(customer, idempotency_key, fingerprint):
    """
    Return the order already created with this key, raise a
    conflict if the key was used with different inputs, or
    return None if the key is unused.
    """
    existing = Sale.objects.filter(
        customer=customer,
        idempotency_key=idempotency_key,
    ).first()

    if existing is None:
        return None
    if existing.request_fingerprint == fingerprint:
        # Same key, same inputs — return existing order.
        return existing
    # Same key, different inputs — conflict.
    raise IdempotencyConflict(
        "This idempotency key was already used "
        "with different order details."
    )


@transaction.atomic
def create_order(
    *,
    user,
    shipping_address_id,
    shipping_method_id,
    idempotency_key,
    notes='',
    billing_address_id=None,
):
    """
    Create a storefront order from the user's
    active cart.

    Idempotency is checked FIRST, before any cart
    validation.

    - Same idempotency_key + same fingerprint:
      return existing order.
    - Same idempotency_key + different fingerprint:
      raise conflict (409 at API layer).
    - No existing order: create new.

    The entire operation is atomic — any failure
    rolls back all changes.
    """
    # --- Step 0: Validate idempotency key ---
    if not idempotency_key or not str(
        idempotency_key
    ).strip():
        raise ValidationError(
            "idempotency_key is required."
        )

    # --- Step 1: Idempotency (before cart) ---
    fingerprint = _build_fingerprint(
        shipping_address_id,
        shipping_method_id,
        notes,
        billing_address_id,
    )

    customer = user.customer_profile
    existing = _find_idempotent_order(
        customer, idempotency_key, fingerprint
    )
    if existing is not None:
        return existing

    # --- Step 2: Cart validation ---
    cart = get_active_cart(user=user)
    if cart is None:
        # A same-key request may have committed and checked the
        # cart out since the lookup above; replay it, not an error.
        existing = _find_idempotent_order(
            customer, idempotency_key, fingerprint
        )
        if existing is not None:
            return existing
        raise ValidationError(
            "No active cart found."
        )

    # Lock the cart so concurrent checkouts of the same cart run
    # one at a time, then re-read it: a request that waited here
    # must not create a second order from a cart that was just
    # checked out.
    cart = Cart.objects.select_for_update().get(pk=cart.pk)
    # The order that just checked this cart out may have used the
    # same key; return it (or the conflict) rather than an error.
    existing = _find_idempotent_order(
        customer, idempotency_key, fingerprint
    )
    if existing is not None:
        return existing
    if cart.status != CartStatus.ACTIVE or not cart.is_active:
        raise ValidationError(
            "No active cart found."
        )

    cart_items = _validate_cart_items(cart)
    product_errors = _validate_products(cart_items)
    if product_errors:
        raise ValidationError(product_errors)

    # --- Step 3: Resolve variants and prices ---
    resolved_items = []
    subtotal = decimal.Decimal("0.00")
    now = timezone.now()
    for item in cart_items:
        product = item.product
        variant = _resolve_variant(product)
        priced = resolve_price(product, now)
        unit_price = priced.price
        line_total = (
            unit_price * item.quantity
        )
        subtotal += line_total
        resolved_items.append({
            'product_variant': variant,
            'quantity': item.quantity,
            'unit_price': unit_price,
            'original_unit_price': product.current_selling_price,
            'campaign': priced.campaign,
            'line_total': line_total,
            'product_name': product.name,
            'variant_sku': variant.sku,
        })

    # --- Step 4: Validate address ---
    address = _validate_address(
        user, shipping_address_id
    )
    billing_address = _validate_billing_address(
        user, billing_address_id
    )

    # --- Step 5: Validate shipping ---
    shipping = _resolve_shipping(
        address, shipping_method_id, subtotal
    )
    shipping_charge = shipping['shipping_charge']

    # --- Step 6: Get COD payment method ---
    # sale_api and inventory_api raise Django's
    # ValidationError, which DRF does not translate;
    # re-raise as an API error so clients get a 400.
    try:
        cod_pm = get_or_create_cod_payment_method(
            user=user
        )
    except DjangoValidationError as exc:
        raise ValidationError(exc.messages) from exc

    # --- Step 7: Create Sale ---
    discount = decimal.Decimal("0.00")
    tax = decimal.Decimal("0.00")
    grand_total = (
        subtotal - discount
        + tax + shipping_charge
    )

    try:
        # The nested atomic block creates a savepoint.
        # A uniqueness race must not poison the outer
        # order transaction before we read the winner.
        with transaction.atomic():
            sale = Sale.objects.create(
                customer=customer,
                payment_method=cod_pm,
                sale_date=timezone.now().date(),
                channel=Sale.SaleChannel.WEBSITE,
                status=SaleStatus.PENDING,
                payment_status=PaymentStatus.UNPAID,
                subtotal_amount=subtotal,
                discount_amount=discount,
                tax_amount=tax,
                shipping_amount=shipping_charge,
                total_amount=grand_total,
                shipping_address_snapshot=(
                    _snapshot_address(address)
                ),
                billing_address_snapshot=(
                    _snapshot_address(billing_address or address)
                ),
                shipping_method_snapshot={
                    'id': shipping['method_id'],
                    'name': shipping['method_name'],
                    'code': shipping['method_code'],
                },
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                notes=notes,
                created_by=user,
                updated_by=user,
            )
    except IntegrityError:
        # Concurrent insert with same
        # idempotency_key. Fetch and compare
        # fingerprints.
        existing = Sale.objects.filter(
            customer=customer,
            idempotency_key=idempotency_key,
        ).first()
        if existing is not None:
            if (
                existing.request_fingerprint
                == fingerprint
            ):
                return existing
            raise IdempotencyConflict(
                "This idempotency key was already used "
                "with different order details."
            )
        raise

    # Assign the same invoice format used by existing POS sales.
    sale.invoice_number = (
        f"{settings.INVOICE_NUMBER_PREFIX}-"
        f"{sale.sale_date.strftime('%Y%m%d')}-{sale.id:06d}"
    )
    sale.save(update_fields=["invoice_number", "updated_at"])

    # --- Step 8: Create SaleItems ---
    for item in resolved_items:
        SaleItem.objects.create(
            sale=sale,
            product_variant=(
                item['product_variant']
            ),
            quantity=item['quantity'],
            unit_price=item['unit_price'],
            original_unit_price=item['original_unit_price'],
            campaign=item['campaign'],
            campaign_name=(
                item['campaign'].name if item['campaign'] else ''
            ),
            line_total=item['line_total'],
        )

    # --- Step 9: Reserve inventory ---
    # Only variants with an inventory ledger are
    # reserved. A variant without one (imported
    # catalogue product, no opening stock yet) is
    # sold untracked: no reservation, no expiry,
    # no deduction at confirmation.
    reserve_items = [
        {
            'product_variant': (
                item['product_variant']
            ),
            'quantity': item['quantity'],
        }
        for item in resolved_items
        if is_stock_tracked(item['product_variant'])
    ]
    if reserve_items:
        try:
            reserve_stock(
                sale, reserve_items, user=user
            )
        except DjangoValidationError as exc:
            raise ValidationError(
                exc.messages
            ) from exc

    # --- Step 10: Mark cart CHECKED_OUT ---
    cart.status = CartStatus.CHECKED_OUT
    cart.updated_by = user
    cart.save(
        update_fields=[
            'status',
            'updated_by',
            'updated_at',
        ]
    )

    transaction.on_commit(
        lambda sale_id=sale.id: _queue_order_email_after_commit(
            sale_id, EmailType.ORDER_CONFIRMATION
        )
    )
    schedule_order_notifications(
        sale.id, EmailType.ORDER_PLACED_NOTIFICATION
    )
    return sale


@transaction.atomic
def cancel_order(*, user, sale):
    """
    Cancel a pending storefront order.

    Only PENDING orders can be cancelled.
    Releases active reservations idempotently.

    Returns the cancelled sale.
    """
    # Lock the row and validate against the committed status
    # so a concurrent staff confirmation cannot be overwritten.
    sale = (
        Sale.objects.select_for_update(of=("self",))
        .select_related("customer")
        .get(pk=sale.pk)
    )

    if sale.channel != Sale.SaleChannel.WEBSITE:
        raise ValidationError(
            "Only storefront orders can be cancelled here."
        )

    if sale.customer.user_id != user.id:
        raise ValidationError(
            "You do not have permission to cancel this order."
        )

    if sale.status != SaleStatus.PENDING:
        raise ValidationError(
            "Only pending orders can be cancelled."
        )

    release_reservations(sale, user=user)

    sale.status = SaleStatus.CANCELLED
    sale.updated_by = user
    sale.save(
        update_fields=[
            'status',
            'updated_by',
            'updated_at',
        ]
    )

    transaction.on_commit(
        lambda sale_id=sale.id: _queue_order_email_after_commit(
            sale_id, EmailType.ORDER_CANCELLED
        )
    )
    schedule_order_notifications(
        sale.id,
        EmailType.ORDER_CANCELLED_NOTIFICATION,
        cancelled_by="the customer",
    )
    return sale


# ── Reservation expiry ───────────────────────


def _expired_pending_orders(now):
    """
    PENDING storefront orders that hold reservations, none of
    which is still active and unexpired.

    Matches both orders whose reservations are ACTIVE but past
    ``expires_at`` and orders whose reservations were already
    released by the inventory expiry command.
    """
    reservations = InventoryReservation.objects.filter(
        sale=OuterRef("pk"),
    )
    valid_reservations = reservations.filter(
        status=ReservationStatus.ACTIVE,
        expires_at__gt=now,
    )
    return (
        Sale.objects.filter(
            channel=Sale.SaleChannel.WEBSITE,
            status=SaleStatus.PENDING,
        )
        .filter(Exists(reservations))
        .exclude(Exists(valid_reservations))
    )


@transaction.atomic
def _expire_pending_order(sale_id, now):
    """
    Cancel one expired PENDING order. Returns True if it was
    cancelled.

    The Sale row is locked first, as confirmation and customer
    cancellation do, and the expiry is re-checked under the lock.
    """
    sale = (
        Sale.objects.select_for_update(of=("self",))
        .get(pk=sale_id)
    )
    if not _expired_pending_orders(now).filter(pk=sale.pk).exists():
        return False

    release_reservations(sale)

    sale.status = SaleStatus.CANCELLED
    sale.save(update_fields=["status", "updated_at"])

    transaction.on_commit(
        lambda: _queue_order_email_after_commit(
            sale_id,
            EmailType.ORDER_CANCELLED,
            extra_context={"reservation_expired": True},
        )
    )
    return True


def expire_pending_orders(batch_size=100):
    """
    Cancel PENDING storefront orders whose stock reservation
    expired before staff confirmed them, then release any other
    expired reservations.

    Safe to rerun: each order is cancelled in its own transaction,
    and an order confirmed or cancelled meanwhile is skipped.

    Returns ``(cancelled_orders, released_reservations)``.
    """
    now = timezone.now()
    cancelled = 0
    last_id = 0
    while True:
        sale_ids = list(
            _expired_pending_orders(now)
            .filter(pk__gt=last_id)
            .order_by("pk")
            .values_list("pk", flat=True)[:batch_size]
        )
        if not sale_ids:
            break
        last_id = sale_ids[-1]
        for sale_id in sale_ids:
            if _expire_pending_order(sale_id, now):
                cancelled += 1

    released = expire_reservations()
    return cancelled, released
