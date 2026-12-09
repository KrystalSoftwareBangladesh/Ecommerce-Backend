from decimal import Decimal

from rest_framework.test import APITestCase

from EcommerceBackend.core.choices import ModerationStatus
from product_api.models import Product
from review_api.models import Review
from user_api.models import User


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
