import datetime
from decimal import Decimal

from rest_framework.test import APITestCase

from EcommerceBackend.core.choices import ModerationStatus
from customer_api.models import CustomerProfile
from product_api.models import Product, ProductVariant
from review_api.models import Review
from sale_api.models import Sale, SaleItem, SaleStatus
from user_api.models import User


def create_order(user, product, status=SaleStatus.PENDING):
    """An order of one variant of `product` by `user`'s customer profile."""
    customer, _ = CustomerProfile.objects.get_or_create(user=user)
    variant, _ = ProductVariant.objects.get_or_create(
        product=product,
        defaults={'sku': f'SKU-{product.id}'},
    )
    sale = Sale.objects.create(
        customer=customer,
        sale_date=datetime.date.today(),
        status=status,
    )
    SaleItem.objects.create(
        sale=sale,
        product_variant=variant,
        quantity=1,
        unit_price=Decimal('1000.00'),
        line_total=Decimal('1000.00'),
    )
    return sale


class StorefrontReviewApiTests(APITestCase):
    def setUp(self):
        self.product = Product.objects.create(
            name='Gaming Laptop',
            current_selling_price=Decimal('1000.00'),
        )
        self.author = User.objects.create_user(
            email='author@example.com',
            username='author',
            password='pass12345',
            first_name='Rahim',
            last_name='Uddin',
        )
        self.other = User.objects.create_user(
            email='other@example.com',
            username='other',
            password='pass12345',
        )
        self.reviews_url = (
            f'/api/v1/products/{self.product.id}/reviews/'
        )
        self.summary_url = (
            f'/api/v1/products/{self.product.id}/review-summary/'
        )

    def _review(self, user, status, rating=5):
        return Review.objects.create(
            product=self.product,
            created_by=user,
            updated_by=user,
            rating=rating,
            title='Title',
            body='Body',
            status=status,
        )

    def test_public_list_shows_only_approved_reviews(self):
        approved = self._review(self.author, ModerationStatus.APPROVED)
        self._review(self.other, ModerationStatus.PENDING)

        response = self.client.get(self.reviews_url)

        self.assertEqual(response.status_code, 200)
        ids = [item['id'] for item in response.data['results']]
        self.assertEqual(ids, [approved.id])

    def test_author_sees_own_pending_review(self):
        pending = self._review(self.author, ModerationStatus.PENDING)
        self._review(self.other, ModerationStatus.PENDING)
        self.client.force_authenticate(user=self.author)

        response = self.client.get(self.reviews_url)

        ids = [item['id'] for item in response.data['results']]
        self.assertEqual(ids, [pending.id])

    def test_public_list_does_not_expose_reviewer_contact_details(self):
        self._review(self.author, ModerationStatus.APPROVED)

        for url in (self.reviews_url, '/api/v1/reviews/'):
            response = self.client.get(url)

            reviewer = response.data['results'][0]['created_by']
            self.assertEqual(
                reviewer,
                {'id': self.author.id, 'full_name': 'Rahim Uddin'},
            )

    def test_create_review_is_pending_and_duplicate_is_rejected(self):
        create_order(self.author, self.product)
        self.client.force_authenticate(user=self.author)
        payload = {
            'product': self.product.id,
            'rating': 4,
            'title': 'Solid',
            'body': 'Runs every game I play.',
        }

        first = self.client.post('/api/v1/reviews/', payload)
        second = self.client.post('/api/v1/reviews/', payload)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.data['status'], ModerationStatus.PENDING)
        self.assertTrue(first.data['is_verified_purchase'])
        self.assertEqual(second.status_code, 400)
        self.assertEqual(
            second.data['detail'],
            'You have already reviewed this product.',
        )

    def test_create_review_requires_authentication(self):
        response = self.client.post('/api/v1/reviews/', {
            'product': self.product.id,
            'rating': 5,
            'title': 'Great',
            'body': 'Great laptop.',
        })

        self.assertEqual(response.status_code, 401)

    def test_create_review_rejects_out_of_range_rating(self):
        create_order(self.author, self.product)
        self.client.force_authenticate(user=self.author)

        response = self.client.post('/api/v1/reviews/', {
            'product': self.product.id,
            'rating': 6,
            'title': 'Great',
            'body': 'Great laptop.',
        })

        self.assertEqual(response.status_code, 400)
        self.assertIn('rating', response.data['errors'])

    def test_summary_counts_only_approved_reviews(self):
        self._review(self.author, ModerationStatus.APPROVED, rating=4)
        self._review(self.other, ModerationStatus.PENDING, rating=1)

        response = self.client.get(self.summary_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data,
            {'average_rating': 4.0, 'total_reviews': 1},
        )


class ReviewRequiresOrderTests(APITestCase):
    """Only a user who has ordered the product may review it."""

    def setUp(self):
        self.product = Product.objects.create(
            name='Monitor',
            current_selling_price=Decimal('300.00'),
        )
        self.user = User.objects.create_user(
            email='buyer@example.com',
            username='buyer',
            password='pass12345',
        )
        self.eligibility_url = (
            f'/api/v1/products/{self.product.id}/review-eligibility/'
        )
        self.payload = {
            'product': self.product.id,
            'rating': 5,
            'title': 'Great',
            'body': 'Great monitor.',
        }

    def _order(self, status=SaleStatus.PENDING, product=None):
        return create_order(self.user, product or self.product, status)

    def _eligibility(self):
        self.client.force_authenticate(user=self.user)
        return self.client.get(self.eligibility_url)

    def test_user_without_order_cannot_review(self):
        self.client.force_authenticate(user=self.user)

        response = self.client.post('/api/v1/reviews/', self.payload)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data['message'],
            'Only customers who have ordered this product can review it.',
        )
        self.assertFalse(Review.objects.exists())

    def test_order_of_another_product_does_not_qualify(self):
        other_product = Product.objects.create(
            name='Keyboard',
            current_selling_price=Decimal('50.00'),
        )
        self._order(product=other_product)

        response = self._eligibility()

        self.assertEqual(
            response.data,
            {'can_review': False, 'reason': 'NOT_PURCHASED'},
        )

    def test_every_active_order_status_qualifies(self):
        qualifying = [
            status for status in SaleStatus.values
            if status not in (SaleStatus.CANCELLED, SaleStatus.RETURNED)
        ]
        for status in qualifying:
            with self.subTest(status=status):
                Sale.objects.all().delete()
                self._order(status=status)

                response = self._eligibility()

                self.assertEqual(
                    response.data,
                    {'can_review': True, 'reason': None},
                )

    def test_cancelled_returned_and_deleted_orders_do_not_qualify(self):
        self._order(status=SaleStatus.CANCELLED)
        self._order(status=SaleStatus.RETURNED)
        deleted = self._order(status=SaleStatus.DELIVERED)
        deleted.soft_delete()

        response = self._eligibility()

        self.assertEqual(
            response.data,
            {'can_review': False, 'reason': 'NOT_PURCHASED'},
        )

    def test_staff_without_order_cannot_review(self):
        self.user.role = 'STAFF'
        self.user.is_staff = True
        self.user.save()

        response = self._eligibility()

        self.assertEqual(response.data['reason'], 'NOT_PURCHASED')

    def test_existing_review_reports_already_reviewed(self):
        self._order()
        self.client.force_authenticate(user=self.user)
        self.client.post('/api/v1/reviews/', self.payload)

        response = self.client.get(self.eligibility_url)

        self.assertEqual(
            response.data,
            {'can_review': False, 'reason': 'ALREADY_REVIEWED'},
        )

    def test_eligibility_requires_authentication(self):
        response = self.client.get(self.eligibility_url)

        self.assertEqual(response.status_code, 401)
