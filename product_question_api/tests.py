from decimal import Decimal

from django.contrib.auth.models import Permission
from django.core.cache import cache
from rest_framework.test import APITestCase

from customer_api.models import CustomerProfile
from product_api.models import Product
from user_api.models import User

from product_question_api.models import (
    ProductQuestion,
    ProductQuestionSource,
    ProductQuestionStatus,
)


def grant(user, *codenames):
    user.user_permissions.add(*Permission.objects.filter(
        content_type__app_label='product_question_api',
        codename__in=codenames,
    ))


class ProductQuestionTestCase(APITestCase):
    def setUp(self):
        cache.clear()  # throttle history
        self.product = Product.objects.create(
            name='Gaming Laptop',
            current_selling_price=Decimal('1000.00'),
        )
        self.url = f'/api/v1/products/{self.product.id}/questions/'
        self.customer = User.objects.create_user(
            email='customer@example.com',
            username='customer',
            password='pass12345',
            first_name='Rahim',
        )

    def _question(self, status, asked_by=None, answer=''):
        return ProductQuestion.objects.create(
            product=self.product,
            asked_by=asked_by,
            asker_name='Someone',
            question='Does it support Wi-Fi 7?',
            answer=answer,
            status=status,
        )


class StorefrontQuestionReadTests(ProductQuestionTestCase):
    def test_public_list_shows_only_published_questions(self):
        published = self._question(
            ProductQuestionStatus.PUBLISHED, answer='Yes.')
        self._question(ProductQuestionStatus.PENDING, self.customer)
        self._question(ProductQuestionStatus.HIDDEN, answer='Yes.')

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        ids = [item['id'] for item in response.data['results']]
        self.assertEqual(ids, [published.id])

    def test_signed_in_asker_also_sees_own_pending_question(self):
        own = self._question(ProductQuestionStatus.PENDING, self.customer)
        other = User.objects.create_user(
            email='other@example.com', username='other', password='x')
        self._question(ProductQuestionStatus.PENDING, other)
        self.client.force_authenticate(self.customer)

        response = self.client.get(self.url)

        ids = [item['id'] for item in response.data['results']]
        self.assertEqual(ids, [own.id])

    def test_public_payload_has_no_account_or_contact_details(self):
        question = self._question(
            ProductQuestionStatus.PUBLISHED, self.customer, answer='Yes.')
        question.contact_email = 'guest@example.com'
        question.contact_phone = '01711000000'
        question.save()

        item = self.client.get(self.url).data['results'][0]

        for field in ('asked_by', 'contact_email', 'contact_phone'):
            self.assertNotIn(field, item)


class StorefrontAskTests(ProductQuestionTestCase):
    def test_signed_in_user_asks_as_themselves(self):
        self.client.force_authenticate(self.customer)

        response = self.client.post(
            self.url, {'question': 'Is the RAM upgradable?'}, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['status'], 'PENDING')
        question = ProductQuestion.objects.get()
        self.assertEqual(question.asked_by, self.customer)
        self.assertEqual(question.asker_name, 'Rahim')
        self.assertEqual(question.source, ProductQuestionSource.CUSTOMER)

    def test_guest_needs_a_name_and_an_email_or_phone(self):
        response = self.client.post(
            self.url, {'question': 'Is the RAM upgradable?'}, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('name', response.data['errors'])
        self.assertIn('contact', response.data['errors'])
        self.assertFalse(ProductQuestion.objects.exists())

    def test_guest_with_new_email_gets_a_password_less_account(self):
        response = self.client.post(self.url, {
            'question': 'Is the RAM upgradable?',
            'name': 'Karim',
            'email': 'Karim@Example.com',
        }, format='json')

        self.assertEqual(response.status_code, 201)
        user = User.objects.get(email='karim@example.com')
        self.assertEqual(user.role, 'CUSTOMER')
        self.assertFalse(user.has_usable_password())
        self.assertEqual(user.customer_profile.customer_type, 'WEBSITE')
        question = ProductQuestion.objects.get()
        self.assertEqual(question.asked_by, user)
        self.assertEqual(question.contact_email, 'karim@example.com')

    def test_guest_with_phone_only_gets_a_contact_only_account(self):
        response = self.client.post(self.url, {
            'question': 'Is the RAM upgradable?',
            'name': 'Karim',
            'phone': '+880 1711-000 000',
        }, format='json')

        self.assertEqual(response.status_code, 201)
        profile = CustomerProfile.objects.get(phone='+8801711000000')
        self.assertIsNone(profile.user.email)
        self.assertFalse(profile.user.has_usable_password())
        self.assertEqual(
            ProductQuestion.objects.get().asked_by, profile.user)

    def test_guest_with_invalid_phone_is_rejected(self):
        response = self.client.post(self.url, {
            'question': 'Is the RAM upgradable?',
            'name': 'Karim',
            'phone': 'call me',
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.exclude(pk=self.customer.pk).exists())

    def test_guest_with_existing_email_is_linked_and_account_unchanged(self):
        users_before = User.objects.count()

        response = self.client.post(self.url, {
            'question': 'Is the RAM upgradable?',
            'name': 'Not Rahim',
            'email': 'CUSTOMER@example.com',
            'phone': '01999000000',
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(User.objects.count(), users_before)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.first_name, 'Rahim')
        self.assertFalse(
            CustomerProfile.objects.filter(user=self.customer).exists())
        question = ProductQuestion.objects.get()
        self.assertEqual(question.asked_by, self.customer)
        self.assertEqual(question.asker_name, 'Not Rahim')

    def test_guest_with_existing_phone_is_linked(self):
        profile = CustomerProfile.objects.create(
            user=self.customer, phone='01711000000')

        self.client.post(self.url, {
            'question': 'Is the RAM upgradable?',
            'name': 'Karim',
            'phone': '01711-000000',
        }, format='json')

        self.assertEqual(ProductQuestion.objects.get().asked_by, profile.user)

    def test_guest_asking_is_rate_limited(self):
        payload = {
            'question': 'Is the RAM upgradable?',
            'name': 'Karim',
            'email': 'karim@example.com',
        }
        for _ in range(5):
            self.assertEqual(
                self.client.post(self.url, payload, format='json')
                .status_code, 201)

        response = self.client.post(self.url, payload, format='json')

        self.assertEqual(response.status_code, 429)


class SignupAfterGuestQuestionTests(ProductQuestionTestCase):
    def test_signup_with_guest_email_points_to_forgot_password(self):
        self.client.post(self.url, {
            'question': 'Is the RAM upgradable?',
            'name': 'Karim',
            'email': 'karim@example.com',
        }, format='json')

        response = self.client.post('/api/v1/auth/register/', {
            'email': 'karim@example.com',
            'password': 'Str0ngPass!word',
            'confirm_password': 'Str0ngPass!word',
            'first_name': 'Karim',
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('Forgot password', str(response.data))
        user = User.objects.get(email='karim@example.com')
        self.assertFalse(user.has_usable_password())


class StaffQuestionApiTests(ProductQuestionTestCase):
    def setUp(self):
        super().setUp()
        self.staff = User.objects.create_user(
            email='staff@example.com', username='staff', password='x',
            role='STAFF')
        self.admin_url = '/api/v1/product-questions/'

    def test_customer_without_permission_cannot_list(self):
        self.client.force_authenticate(self.customer)

        response = self.client.get(self.admin_url)

        self.assertEqual(response.status_code, 403)

    def test_view_permission_lists_every_status_with_contact(self):
        question = self._question(
            ProductQuestionStatus.PENDING, self.customer)
        question.contact_phone = '01711000000'
        question.save()
        grant(self.staff, 'view_productquestion')
        self.client.force_authenticate(self.staff)

        response = self.client.get(self.admin_url)

        self.assertEqual(response.status_code, 200)
        item = response.data['results'][0]
        self.assertEqual(item['contact_phone'], '01711000000')
        self.assertEqual(item['asked_by']['email'], 'customer@example.com')

    def test_answer_publishes_and_needs_change_permission(self):
        question = self._question(
            ProductQuestionStatus.PENDING, self.customer)
        url = f'{self.admin_url}{question.id}/answer/'
        grant(self.staff, 'view_productquestion')
        self.client.force_authenticate(self.staff)

        denied = self.client.post(url, {'answer': 'Yes.'}, format='json')
        grant(self.staff, 'change_productquestion')
        self.staff = User.objects.get(pk=self.staff.pk)  # perm cache
        self.client.force_authenticate(self.staff)
        allowed = self.client.post(url, {'answer': ' Yes. '}, format='json')

        self.assertEqual(denied.status_code, 403)
        self.assertEqual(allowed.status_code, 200)
        question.refresh_from_db()
        self.assertEqual(question.status, ProductQuestionStatus.PUBLISHED)
        self.assertEqual(question.answer, 'Yes.')
        self.assertEqual(question.answered_by, self.staff)
        self.assertEqual(
            [i['id'] for i in self.client.get(self.url).data['results']],
            [question.id],
        )

    def test_hide_removes_from_storefront_and_publish_needs_answer(self):
        answered = self._question(
            ProductQuestionStatus.PUBLISHED, answer='Yes.')
        unanswered = self._question(ProductQuestionStatus.PENDING)
        grant(self.staff, 'change_productquestion')
        self.client.force_authenticate(self.staff)

        hide = self.client.post(f'{self.admin_url}{answered.id}/hide/')
        publish = self.client.post(
            f'{self.admin_url}{unanswered.id}/publish/')

        self.assertEqual(hide.status_code, 200)
        self.assertEqual(publish.status_code, 400)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get(self.url).data['results'], [])

    def test_staff_faq_is_created_published(self):
        grant(self.staff, 'add_productquestion')
        self.client.force_authenticate(self.staff)

        response = self.client.post(self.admin_url, {
            'product': self.product.id,
            'question': 'What is the warranty?',
            'answer': '2 years.',
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['status'], 'PUBLISHED')
        self.assertEqual(response.data['source'], 'STAFF')

    def test_published_answer_cannot_be_cleared(self):
        question = self._question(
            ProductQuestionStatus.PUBLISHED, answer='Yes.')
        grant(self.staff, 'change_productquestion')
        self.client.force_authenticate(self.staff)

        response = self.client.patch(
            f'{self.admin_url}{question.id}/', {'answer': ''},
            format='json')

        self.assertEqual(response.status_code, 400)

    def test_delete_is_a_soft_delete(self):
        question = self._question(
            ProductQuestionStatus.PUBLISHED, answer='Yes.')
        grant(self.staff, 'delete_productquestion')
        self.client.force_authenticate(self.staff)

        response = self.client.delete(f'{self.admin_url}{question.id}/')

        self.assertEqual(response.status_code, 204)
        question.refresh_from_db()
        self.assertFalse(question.is_active)
