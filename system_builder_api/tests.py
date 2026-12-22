from decimal import Decimal

from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from category_api.models import Category
from category_api.services import delete_category
from product_api.models import Product, ProductVariant
from system_builder_api.models import (
    Builder,
    BuilderStep,
    BuilderStepCategory,
    BuilderStepGroup,
)
from system_builder_api.services import (
    delete_builder,
    delete_builder_step,
    reorder_builder_step,
    get_step_eligible_products,
)
from user_api.models import User


def _grant(user, model, codename):
    content_type = ContentType.objects.get_for_model(model)
    permission = Permission.objects.get(
        codename=codename,
        content_type=content_type,
    )
    user.user_permissions.add(permission)
    return User.objects.get(pk=user.pk)


class BuilderModelTests(APITestCase):
    def test_slug_is_generated_and_unique(self):
        first = Builder.objects.create(name='PC Builder')
        # Different name (uniqueness-constrained), same slugified form,
        # to exercise the slug collision counter.
        second = Builder.objects.create(name='PC Builder!!!')

        self.assertEqual(first.slug, 'pc-builder')
        self.assertEqual(second.slug, 'pc-builder-1')

    def test_step_slug_is_unique_per_builder_not_globally(self):
        pc_builder = Builder.objects.create(name='PC Builder')
        cc_builder = Builder.objects.create(name='CC Builder')

        pc_ram = BuilderStep.objects.create(builder=pc_builder, name='RAM')
        cc_ram = BuilderStep.objects.create(builder=cc_builder, name='RAM')

        self.assertEqual(pc_ram.slug, 'ram')
        self.assertEqual(cc_ram.slug, 'ram')

    def test_step_display_order_auto_increments_when_unset(self):
        builder = Builder.objects.create(name='PC Builder')

        first = BuilderStep.objects.create(builder=builder, name='CPU')
        second = BuilderStep.objects.create(builder=builder, name='RAM')

        self.assertEqual(first.display_order, 1)
        self.assertEqual(second.display_order, 2)

    def test_step_display_order_does_not_collide_after_soft_delete(self):
        builder = Builder.objects.create(name='PC Builder')

        first = BuilderStep.objects.create(builder=builder, name='CPU')
        second = BuilderStep.objects.create(builder=builder, name='RAM')
        first.soft_delete()

        # max() over the still-active siblings (just `second`, at 2),
        # not count() (which would see 1 active sibling and reassign
        # position 2 again, colliding with `second`).
        third = BuilderStep.objects.create(builder=builder, name='Storage')
        self.assertEqual(third.display_order, 3)


class BuilderServiceTests(APITestCase):
    def setUp(self):
        self.builder = Builder.objects.create(name='PC Builder')
        self.step = BuilderStep.objects.create(
            builder=self.builder, name='RAM',
        )
        self.category = Category.objects.create(name='DDR4 RAM')

    def test_delete_builder_blocked_with_active_step(self):
        with self.assertRaises(ValidationError):
            delete_builder(builder=self.builder)

    def test_delete_builder_allowed_once_steps_removed(self):
        self.step.soft_delete()
        delete_builder(builder=self.builder)
        self.builder.refresh_from_db()
        self.assertFalse(self.builder.is_active)

    def test_delete_step_blocked_with_active_mapping(self):
        BuilderStepCategory.objects.create(
            builder_step=self.step, category=self.category,
        )
        with self.assertRaises(ValidationError):
            delete_builder_step(builder_step=self.step)

    def test_delete_step_allowed_without_mapping(self):
        delete_builder_step(builder_step=self.step)
        self.step.refresh_from_db()
        self.assertFalse(self.step.is_active)

    def test_category_delete_blocked_when_mapped_to_active_step(self):
        BuilderStepCategory.objects.create(
            builder_step=self.step, category=self.category,
        )
        with self.assertRaises(ValidationError) as ctx:
            delete_category(category=self.category)
        self.assertIn('builder_steps', ctx.exception.detail)

    def test_reorder_step_shifts_siblings(self):
        self.step.display_order = 1
        self.step.save(update_fields=['display_order'])
        second = BuilderStep.objects.create(
            builder=self.builder, name='Storage', display_order=2,
        )

        reorder_builder_step(builder_step=self.step, new_order=2)

        second.refresh_from_db()
        self.step.refresh_from_db()
        self.assertEqual(second.display_order, 1)
        self.assertEqual(self.step.display_order, 2)


class StepEligibleProductsTests(APITestCase):
    def setUp(self):
        self.builder = Builder.objects.create(name='PC Builder')
        self.step = BuilderStep.objects.create(
            builder=self.builder, name='RAM',
        )
        self.parent_category = Category.objects.create(name='RAM')
        self.child_category = Category.objects.create(
            name='DDR5 RAM', parent=self.parent_category,
        )
        BuilderStepCategory.objects.create(
            builder_step=self.step,
            category=self.parent_category,
            include_descendants=True,
        )

        self.eligible_product = Product.objects.create(
            name='Eligible RAM',
            current_selling_price=Decimal('100.00'),
        )
        self.eligible_product.categories.add(self.child_category)

        self.zero_price_product = Product.objects.create(
            name='Zero Price RAM',
            current_selling_price=Decimal('0.00'),
        )
        self.zero_price_product.categories.add(self.child_category)

        self.upcoming_product = Product.objects.create(
            name='Upcoming RAM',
            current_selling_price=Decimal('200.00'),
            is_upcoming=True,
        )
        self.upcoming_product.categories.add(self.child_category)

        self.multi_variant_product = Product.objects.create(
            name='Multi Variant RAM',
            current_selling_price=Decimal('150.00'),
        )
        self.multi_variant_product.categories.add(self.child_category)
        ProductVariant.objects.create(
            product=self.multi_variant_product, sku='MV-1',
        )
        ProductVariant.objects.create(
            product=self.multi_variant_product, sku='MV-2',
        )

        self.unrelated_product = Product.objects.create(
            name='Unrelated Product',
            current_selling_price=Decimal('50.00'),
        )

    def test_eligible_products_include_descendant_category(self):
        from django.contrib.auth.models import AnonymousUser

        queryset = get_step_eligible_products(
            step=self.step, user=AnonymousUser(),
        )
        ids = set(queryset.values_list('id', flat=True))

        self.assertIn(self.eligible_product.id, ids)
        self.assertNotIn(self.zero_price_product.id, ids)
        self.assertNotIn(self.upcoming_product.id, ids)
        self.assertNotIn(self.multi_variant_product.id, ids)
        self.assertNotIn(self.unrelated_product.id, ids)

    def test_products_endpoint_returns_eligible_products(self):
        response = self.client.get(
            f'/api/v1/system-builder/builders/{self.builder.slug}/'
            f'steps/{self.step.slug}/products/'
        )

        self.assertEqual(response.status_code, 200)
        returned_ids = {item['id'] for item in response.data['results']}
        self.assertEqual(returned_ids, {self.eligible_product.id})


class BuilderApiPermissionTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='builder-staff',
            email='builder-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.builder = Builder.objects.create(name='PC Builder')

    def test_anonymous_can_list_active_builders(self):
        response = self.client.get('/api/v1/system-builder/builders/')
        self.assertEqual(response.status_code, 200)

    def test_anonymous_cannot_see_inactive_builder(self):
        self.builder.soft_delete()
        # soft_delete also deactivates; restore flag only, keep active flag
        # off to simulate a deactivated (not deleted) builder.
        self.builder.deleted_at = None
        self.builder.save(update_fields=['deleted_at'])

        response = self.client.get(
            f'/api/v1/system-builder/builders/{self.builder.slug}/'
        )
        self.assertEqual(response.status_code, 404)

    def test_anonymous_cannot_create_builder(self):
        response = self.client.post(
            '/api/v1/system-builder/builders/', {'name': 'CC Builder'},
        )
        self.assertEqual(response.status_code, 401)

    def test_authenticated_without_permission_cannot_create_builder(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.post(
            '/api/v1/system-builder/builders/', {'name': 'CC Builder'},
        )
        self.assertEqual(response.status_code, 403)

    def test_authenticated_with_permission_can_create_builder(self):
        self.user = _grant(self.user, Builder, 'add_builder')
        self.client.force_authenticate(user=self.user)

        response = self.client.post(
            '/api/v1/system-builder/builders/', {'name': 'CC Builder'},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['slug'], 'cc-builder')

    def test_update_rejects_duplicate_slug_within_same_builder(self):
        self.user = _grant(self.user, BuilderStep, 'add_builderstep')
        self.user = _grant(self.user, BuilderStep, 'change_builderstep')
        self.client.force_authenticate(user=self.user)

        first = BuilderStep.objects.create(builder=self.builder, name='CPU')
        second = BuilderStep.objects.create(builder=self.builder, name='RAM')

        response = self.client.patch(
            f'/api/v1/system-builder/builder-steps/{second.id}/',
            {'slug': first.slug},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        second.refresh_from_db()
        self.assertNotEqual(second.slug, first.slug)

    def test_steps_action_only_lists_active_ordered_steps(self):
        first = BuilderStep.objects.create(
            builder=self.builder, name='Processor', display_order=2,
        )
        BuilderStep.objects.create(
            builder=self.builder, name='Motherboard', display_order=1,
        )
        inactive = BuilderStep.objects.create(
            builder=self.builder, name='Casing', display_order=3,
        )
        inactive.soft_delete()

        response = self.client.get(
            f'/api/v1/system-builder/builders/{self.builder.slug}/steps/'
        )

        self.assertEqual(response.status_code, 200)
        names = [item['name'] for item in response.data]
        self.assertEqual(names, ['Motherboard', first.name])

    def test_bulk_create_step_categories_returns_list_with_contiguous_order(
        self,
    ):
        self.user = _grant(self.user, BuilderStepCategory, 'add_builderstepcategory')
        self.client.force_authenticate(user=self.user)

        step = BuilderStep.objects.create(builder=self.builder, name='RAM')
        cat_a = Category.objects.create(name='DDR4 RAM')
        cat_b = Category.objects.create(name='DDR5 RAM')

        response = self.client.post(
            '/api/v1/system-builder/builder-step-categories/',
            {
                'builder_step': step.id,
                'categories': [cat_a.id, cat_b.id],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(response.data), 2)
        self.assertEqual(
            [item['category']['id'] for item in response.data],
            [cat_a.id, cat_b.id],
        )
        self.assertEqual(
            [item['display_order'] for item in response.data],
            [1, 2],
        )

    def test_bulk_create_step_categories_rejects_duplicate_ids_in_request(
        self,
    ):
        self.user = _grant(self.user, BuilderStepCategory, 'add_builderstepcategory')
        self.client.force_authenticate(user=self.user)

        step = BuilderStep.objects.create(builder=self.builder, name='RAM')
        category = Category.objects.create(name='DDR4 RAM')

        response = self.client.post(
            '/api/v1/system-builder/builder-step-categories/',
            {
                'builder_step': step.id,
                'categories': [category.id, category.id],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            BuilderStepCategory.objects.filter(builder_step=step).count(), 0,
        )

    def test_bulk_create_step_categories_rejects_already_mapped_category(
        self,
    ):
        self.user = _grant(self.user, BuilderStepCategory, 'add_builderstepcategory')
        self.client.force_authenticate(user=self.user)

        step = BuilderStep.objects.create(builder=self.builder, name='RAM')
        mapped = Category.objects.create(name='DDR4 RAM')
        unmapped = Category.objects.create(name='DDR5 RAM')
        BuilderStepCategory.objects.create(builder_step=step, category=mapped)

        response = self.client.post(
            '/api/v1/system-builder/builder-step-categories/',
            {
                'builder_step': step.id,
                'categories': [mapped.id, unmapped.id],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        # Reject-the-whole-request: the unmapped category is not created
        # either, even though it was itself valid.
        self.assertFalse(
            BuilderStepCategory.objects.filter(
                builder_step=step, category=unmapped,
            ).exists()
        )

    def test_bulk_create_step_categories_requires_permission(self):
        self.client.force_authenticate(user=self.user)

        step = BuilderStep.objects.create(builder=self.builder, name='RAM')
        category = Category.objects.create(name='DDR4 RAM')

        response = self.client.post(
            '/api/v1/system-builder/builder-step-categories/',
            {
                'builder_step': step.id,
                'categories': [category.id],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 403)

    def test_create_step_category_rejects_both_category_and_categories(self):
        self.user = _grant(self.user, BuilderStepCategory, 'add_builderstepcategory')
        self.client.force_authenticate(user=self.user)

        step = BuilderStep.objects.create(builder=self.builder, name='RAM')
        category = Category.objects.create(name='DDR4 RAM')

        response = self.client.post(
            '/api/v1/system-builder/builder-step-categories/',
            {
                'builder_step': step.id,
                'category': category.id,
                'categories': [category.id],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_steps_created_without_order_reorder_contiguously(self):
        self.user = _grant(self.user, BuilderStep, 'add_builderstep')
        self.user = _grant(self.user, BuilderStep, 'change_builderstep')
        self.client.force_authenticate(user=self.user)

        step_ids = []
        for name in ('CPU', 'RAM', 'Storage'):
            response = self.client.post(
                '/api/v1/system-builder/builder-steps/',
                {'builder': self.builder.id, 'name': name},
            )
            self.assertEqual(response.status_code, 201)
            step_ids.append(response.data['id'])

        orders = list(
            BuilderStep.objects.filter(
                id__in=step_ids,
            ).order_by('display_order').values_list(
                'display_order', flat=True,
            )
        )
        self.assertEqual(orders, [1, 2, 3])

        response = self.client.post(
            f'/api/v1/system-builder/builder-steps/{step_ids[2]}/reorder/',
            {'display_order': 1},
        )
        self.assertEqual(response.status_code, 200)

        orders = list(
            BuilderStep.objects.filter(
                id__in=step_ids,
            ).order_by('id').values_list('display_order', flat=True),
        )
        self.assertEqual(sorted(orders), [1, 2, 3])


class BuilderSlugLowercaseTests(APITestCase):
    """Issue #607: slugs are matched case-sensitively in URLs, so the API
    lowercases every submitted builder/step slug."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='slug-staff',
            email='slug-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.user = _grant(self.user, Builder, 'add_builder')
        self.user = _grant(self.user, Builder, 'change_builder')
        self.user = _grant(self.user, BuilderStep, 'add_builderstep')
        self.user = _grant(self.user, BuilderStep, 'change_builderstep')
        self.client.force_authenticate(user=self.user)
        self.builder = Builder.objects.create(name='PC Builder')

    def _create_step(self, slug):
        return self.client.post(
            '/api/v1/system-builder/builder-steps/',
            {'builder': self.builder.id, 'name': 'Processor', 'slug': slug},
            format='json',
        )

    def test_create_step_lowercases_slug(self):
        response = self._create_step('Computer-Processor')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['slug'], 'computer-processor')
        self.assertTrue(
            BuilderStep.objects.filter(slug='computer-processor').exists()
        )

    def test_create_step_rejects_case_variant_duplicate(self):
        BuilderStep.objects.create(
            builder=self.builder, name='CPU', slug='processor',
        )

        response = self._create_step('Processor')

        self.assertEqual(response.status_code, 400)
        self.assertIn('slug', response.data['errors'])
        self.assertEqual(
            BuilderStep.objects.filter(builder=self.builder).count(), 1,
        )

    def test_create_step_still_rejects_invalid_slug(self):
        response = self._create_step('Computer Processor')

        self.assertEqual(response.status_code, 400)
        self.assertIn('slug', response.data['errors'])

    def test_update_step_lowercases_slug(self):
        step = BuilderStep.objects.create(builder=self.builder, name='CPU')

        response = self.client.patch(
            f'/api/v1/system-builder/builder-steps/{step.id}/',
            {'slug': 'Processor'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        step.refresh_from_db()
        self.assertEqual(step.slug, 'processor')

    def test_create_builder_lowercases_slug(self):
        response = self.client.post(
            '/api/v1/system-builder/builders/',
            {'name': 'CC Builder', 'slug': 'CC-Builder'},
            format='json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['slug'], 'cc-builder')

    def test_create_builder_rejects_case_variant_duplicate(self):
        response = self.client.post(
            '/api/v1/system-builder/builders/',
            {'name': 'Gaming Builder', 'slug': 'PC-Builder'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('slug', response.data['errors'])

    def test_update_builder_lowercases_slug(self):
        builder = Builder.objects.create(name='CC Builder')

        response = self.client.patch(
            f'/api/v1/system-builder/builders/{builder.slug}/',
            {'slug': 'CC-Kit'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        builder.refresh_from_db()
        self.assertEqual(builder.slug, 'cc-kit')


class BuilderStepCategoryActiveToggleTests(APITestCase):
    """Issue #611: a mapping can be deactivated/reactivated through the
    API, and an inactive mapping stops contributing eligible products."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='mapping-staff',
            email='mapping-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.user = _grant(
            self.user, BuilderStepCategory, 'change_builderstepcategory',
        )
        self.user = _grant(
            self.user, BuilderStepCategory, 'view_builderstepcategory',
        )
        self.client.force_authenticate(user=self.user)

        self.builder = Builder.objects.create(name='PC Builder')
        self.step = BuilderStep.objects.create(
            builder=self.builder, name='RAM',
        )
        self.category = Category.objects.create(name='DDR5 RAM')
        self.mapping = BuilderStepCategory.objects.create(
            builder_step=self.step, category=self.category,
        )
        self.product = Product.objects.create(
            name='Eligible RAM',
            current_selling_price=Decimal('100.00'),
        )
        self.product.categories.add(self.category)

    def _patch(self, is_active):
        return self.client.patch(
            '/api/v1/system-builder/builder-step-categories/'
            f'{self.mapping.id}/',
            {'is_active': is_active},
            format='json',
        )

    def _eligible_ids(self):
        from django.contrib.auth.models import AnonymousUser

        return set(
            get_step_eligible_products(
                step=self.step, user=AnonymousUser(),
            ).values_list('id', flat=True)
        )

    def test_deactivate_and_reactivate_mapping(self):
        response = self._patch(False)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['is_active'])
        self.mapping.refresh_from_db()
        self.assertFalse(self.mapping.is_active)
        self.assertNotIn(self.product.id, self._eligible_ids())

        response = self._patch(True)
        self.assertEqual(response.status_code, 200)
        self.mapping.refresh_from_db()
        self.assertTrue(self.mapping.is_active)
        self.assertIn(self.product.id, self._eligible_ids())

    def test_list_returns_is_active_and_filters_inactive(self):
        self._patch(False)

        response = self.client.get(
            '/api/v1/system-builder/builder-step-categories/',
            {'builder_step': self.step.id, 'is_active': 'false'},
        )

        self.assertEqual(response.status_code, 200)
        results = response.data['results']
        self.assertEqual([item['id'] for item in results], [self.mapping.id])
        self.assertFalse(results[0]['is_active'])


class BuilderStepGroupTests(APITestCase):
    """Issue #613: a builder's steps can be organised into ordered groups."""

    GROUPS_URL = '/api/v1/system-builder/builder-step-groups/'
    STEPS_URL = '/api/v1/system-builder/builder-steps/'

    def setUp(self):
        self.user = User.objects.create_user(
            username='group-staff',
            email='group-staff@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        for codename in (
            'view_builderstepgroup', 'add_builderstepgroup',
            'change_builderstepgroup', 'delete_builderstepgroup',
        ):
            self.user = _grant(self.user, BuilderStepGroup, codename)
        self.user = _grant(self.user, BuilderStep, 'add_builderstep')
        self.user = _grant(self.user, BuilderStep, 'change_builderstep')
        self.client.force_authenticate(user=self.user)
        self.builder = Builder.objects.create(name='PC Builder')
        self.other_builder = Builder.objects.create(name='CC Builder')

    def _create_group(self, name, builder=None):
        return self.client.post(
            self.GROUPS_URL,
            {'builder': (builder or self.builder).id, 'name': name},
            format='json',
        )

    def test_create_appends_display_order_and_rejects_duplicate_name(self):
        first = self._create_group('Core Components')
        second = self._create_group('Peripherals & Others')
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data['display_order'], 1)
        self.assertEqual(second.data['display_order'], 2)

        duplicate = self._create_group('  core components ')
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn('name', duplicate.data['errors'])

        # The same name is fine on another builder.
        other = self._create_group('Core Components', self.other_builder)
        self.assertEqual(other.status_code, 201, other.data)

    def test_step_group_must_belong_to_the_same_builder(self):
        group = BuilderStepGroup.objects.create(
            builder=self.builder, name='Core Components',
        )
        foreign = BuilderStepGroup.objects.create(
            builder=self.other_builder, name='Core Components',
        )

        created = self.client.post(
            self.STEPS_URL,
            {'builder': self.builder.id, 'name': 'Processor',
             'group': group.id},
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data['group'], group.id)

        rejected = self.client.post(
            self.STEPS_URL,
            {'builder': self.builder.id, 'name': 'Monitor',
             'group': foreign.id},
            format='json',
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('group', rejected.data['errors'])

        step_url = f"{self.STEPS_URL}{created.data['id']}/"
        moved = self.client.patch(
            step_url, {'group': foreign.id}, format='json',
        )
        self.assertEqual(moved.status_code, 400)
        cleared = self.client.patch(step_url, {'group': None}, format='json')
        self.assertEqual(cleared.status_code, 200, cleared.data)
        self.assertIsNone(cleared.data['group'])

    def test_delete_group_ungroups_its_steps(self):
        group = BuilderStepGroup.objects.create(
            builder=self.builder, name='Core Components',
        )
        step = BuilderStep.objects.create(
            builder=self.builder, name='Processor', group=group,
        )

        response = self.client.delete(f'{self.GROUPS_URL}{group.id}/')
        self.assertEqual(response.status_code, 204)

        group.refresh_from_db()
        step.refresh_from_db()
        self.assertIsNotNone(group.deleted_at)
        self.assertIsNone(step.group)
        self.assertIsNone(step.deleted_at)

    def test_public_step_groups_lists_active_groups_in_order(self):
        BuilderStepGroup.objects.create(
            builder=self.builder, name='Peripherals', display_order=2,
        )
        BuilderStepGroup.objects.create(
            builder=self.builder, name='Core', display_order=1,
        )
        BuilderStepGroup.objects.create(
            builder=self.builder, name='Hidden', display_order=3,
            is_active=False,
        )
        self.client.force_authenticate(user=None)

        response = self.client.get(
            f'/api/v1/system-builder/builders/{self.builder.slug}'
            '/step-groups/'
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [g['name'] for g in response.data], ['Core', 'Peripherals'],
        )

    def test_group_api_requires_model_permission(self):
        plain = User.objects.create_user(
            username='no-perm',
            email='no-perm@example.com',
            password='test-pass-123',
            role='STAFF',
        )
        self.client.force_authenticate(user=plain)
        self.assertEqual(self.client.get(self.GROUPS_URL).status_code, 403)


class AdminDeleteGuardTests(APITestCase):
    """The Django admin must not hard-delete past the API guards."""

    def setUp(self):
        self.admin_user = User.objects.create_superuser(
            email='admin-root@example.com', username='admin-root',
            password='secret123',
        )
        self.client.force_login(self.admin_user)
        self.builder = Builder.objects.create(name='Admin Builder')
        self.step = BuilderStep.objects.create(
            builder=self.builder, name='CPU',
        )

    def test_builder_delete_page_is_refused_and_rows_survive(self):
        url = reverse(
            'admin:system_builder_api_builder_delete',
            args=[self.builder.pk],
        )
        self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code,
                         403)
        self.assertTrue(Builder.objects.filter(pk=self.builder.pk).exists())
        self.assertTrue(BuilderStep.objects.filter(pk=self.step.pk).exists())

    def test_step_delete_page_is_refused(self):
        url = reverse(
            'admin:system_builder_api_builderstep_delete',
            args=[self.step.pk],
        )
        self.assertEqual(self.client.post(url, {'post': 'yes'}).status_code,
                         403)
        self.assertTrue(BuilderStep.objects.filter(pk=self.step.pk).exists())

    def test_bulk_delete_action_is_not_offered(self):
        url = reverse('admin:system_builder_api_builder_changelist')
        self.client.post(url, {
            'action': 'delete_selected',
            '_selected_action': [self.builder.pk],
            'post': 'yes',
        })
        self.assertTrue(Builder.objects.filter(pk=self.builder.pk).exists())
        self.assertTrue(BuilderStep.objects.filter(pk=self.step.pk).exists())
