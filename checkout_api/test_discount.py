import datetime
import decimal
from io import BytesIO

from django.utils import timezone

from cart_api.models import Cart, CartItem
from checkout_api.tests import OrderCreationTestBase
from EcommerceBackend.core.choices import CartStatus
from product_api.models import DiscountType
from sale_api.invoice import build_invoice_pdf

D = decimal.Decimal


class DiscountCheckoutTests(OrderCreationTestBase):
    def discount(self, **fields):
        fields.setdefault('discount_type', DiscountType.PERCENTAGE)
        fields.setdefault('discount_value', D('10'))
        for name, value in fields.items():
            setattr(self.product, name, value)
        self.product.save()

    def validate(self):
        response = self.client.post(
            '/api/v1/checkout/validate/',
            {
                'shipping_address_id': self.address.id,
                'shipping_method_id': self.method.id,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def cart_subtotal(self):
        response = self.client.get('/api/v1/carts/active/')
        self.assertEqual(response.status_code, 200, response.data)
        return D(str(response.data['subtotal']))

    def test_cart_checkout_validation_and_order_agree_on_the_discount(self):
        self.discount()  # 500 - 10% = 450, quantity 2

        self.assertEqual(self.cart_subtotal(), D('900.00'))
        data = self.validate()
        self.assertEqual(D(str(data['pricing']['subtotal'])), D('900.00'))
        self.assertEqual(
            D(str(data['cart']['items'][0]['unit_price'])), D('450.00'),
        )

        sale = self._create_order()

        self.assertEqual(sale.subtotal_amount, D('900.00'))
        self.assertEqual(sale.total_amount, D('960.00'))  # + 60 shipping
        self.assertEqual(sale.discount_amount, D('0.00'))
        item = sale.items.get()
        self.assertEqual(item.unit_price, D('450.00'))
        self.assertEqual(item.original_unit_price, D('500.00'))
        self.assertEqual(item.line_total, D('900.00'))

    def test_an_order_without_a_discount_records_the_regular_price_twice(self):
        sale = self._create_order()

        item = sale.items.get()
        self.assertEqual(item.unit_price, D('500.00'))
        self.assertEqual(item.original_unit_price, D('500.00'))

    def test_an_expired_or_future_discount_is_not_charged(self):
        now = timezone.now()
        hour = datetime.timedelta(hours=1)
        self.discount(
            discount_starts_at=now - 2 * hour, discount_ends_at=now - hour,
        )
        self.assertEqual(self.cart_subtotal(), D('1000.00'))

        self.discount(
            discount_starts_at=now + hour, discount_ends_at=now + 2 * hour,
        )
        self.assertEqual(self.cart_subtotal(), D('1000.00'))
        self.assertEqual(self._create_order().subtotal_amount, D('1000.00'))

    def test_a_live_scheduled_discount_is_charged(self):
        now = timezone.now()
        hour = datetime.timedelta(hours=1)
        self.discount(
            discount_starts_at=now - hour, discount_ends_at=now + hour,
        )
        self.assertEqual(self.cart_subtotal(), D('900.00'))

    def test_free_shipping_threshold_sees_the_discounted_subtotal(self):
        self.product.current_selling_price = D('1100.00')
        self.product.save()
        self.assertEqual(
            D(str(self.validate()['pricing']['shipping_charge'])),
            D('0.00'),  # 2 x 1100 = 2200 >= 2000
        )

        self.discount()  # 2 x 990 = 1980 < 2000

        self.assertEqual(
            D(str(self.validate()['pricing']['shipping_charge'])),
            D('60.00'),
        )

    def test_the_customer_order_detail_carries_both_prices(self):
        self.discount()
        sale = self._create_order()

        response = self.client.get(f'/api/v1/orders/{sale.id}/')

        self.assertEqual(response.status_code, 200, response.data)
        item = response.data['items'][0]
        self.assertEqual(D(str(item['unit_price'])), D('450.00'))
        self.assertEqual(D(str(item['original_unit_price'])), D('500.00'))

    def test_the_invoice_shows_what_the_customer_saved(self):
        from pypdf import PdfReader
        from sale_api.models import Sale

        def text(sale):
            sale = Sale.objects.prefetch_related(
                'items__product_variant__product',
            ).get(pk=sale.pk)
            reader = PdfReader(BytesIO(build_invoice_pdf(sale)))
            return '\n'.join(page.extract_text() for page in reader.pages)

        plain = self._create_order(idempotency_key='plain-key-1')
        self.assertNotIn('You saved', text(plain))

        cart = Cart.objects.create(
            created_by=self.user, updated_by=self.user,
            status=CartStatus.ACTIVE,
        )
        CartItem.objects.create(cart=cart, product=self.product, quantity=2)
        self.discount()
        discounted = self._create_order(idempotency_key='discount-key-1')
        printed = text(discounted)
        self.assertIn('You saved', printed)
        self.assertIn('100', printed)  # 2 x (500 - 450)
        self.assertIn('was', printed)
