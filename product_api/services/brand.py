# product_api/services/brand.py
from django.db import transaction, models
from django.db.models import Max
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from product_api.models import Brand


class BrandService:

    @staticmethod
    @transaction.atomic
    def create_brand(*, validated_data, user):
        requested_order = validated_data.get("display_order")

        brands = (
            Brand.objects
            .select_for_update()
            .filter(
                is_active=True,
                deleted_at__isnull=True,
            )
        )

        # max_order = brands.count()
        max_order = brands.aggregate(
            max_order=Max("display_order")
        )["max_order"] or 0

        if requested_order is None or requested_order > max_order + 1:
            requested_order = max_order + 1

        if requested_order < 1:
            requested_order = 1

        brands.filter(
            display_order__gte=requested_order
        ).update(
            display_order=models.F("display_order") + 1
        )

        validated_data["display_order"] = requested_order

        return Brand.objects.create(
            **validated_data,
            created_by=user,
        )

    @staticmethod
    @transaction.atomic
    def update_brand(*, instance, validated_data, user):
        old_order = instance.display_order
        if not instance.is_active:
            # An inactive brand holds no place in the order.
            validated_data.pop("display_order", None)
        new_order = validated_data.get(
            "display_order",
            old_order,
        )

        if new_order < 1:
            new_order = 1

        brands = (
            Brand.objects
            .select_for_update()
            .filter(
                is_active=True,
                deleted_at__isnull=True,
            )
            .exclude(pk=instance.pk)
        )

        # max_order = brands.count() + 1
        max_order = brands.aggregate(
            max_order=Max("display_order")
        )["max_order"] or 0
        max_order += 1

        if new_order > max_order:
            new_order = max_order

        if new_order != old_order:
            if new_order < old_order:
                brands.filter(
                    display_order__gte=new_order,
                    display_order__lt=old_order,
                ).update(
                    display_order=models.F("display_order") + 1
                )

            else:
                brands.filter(
                    display_order__gt=old_order,
                    display_order__lte=new_order,
                ).update(
                    display_order=models.F("display_order") - 1
                )

        validated_data["display_order"] = new_order
        validated_data["updated_by"] = user

        for field, value in validated_data.items():
            setattr(instance, field, value)

        instance.save()

        return instance

    @staticmethod
    @transaction.atomic
    def reorder_brands(*, brand_ids, user):
        """Save a new brand order in one transaction.

        `brand_ids` is the requested order of some active brands (one
        admin page, or all). They take the positions they already hold,
        in the requested order; every other brand keeps its relative
        position. Active brands are then numbered 1..N, which also
        repairs gaps and duplicate values. Returns the given brands in
        their new order.
        """
        if len(set(brand_ids)) != len(brand_ids):
            raise ValidationError(
                {"brand_ids": "Each brand may appear only once."}
            )

        ordered = list(
            Brand.objects
            .select_for_update()
            .filter(is_active=True, deleted_at__isnull=True)
            .order_by("display_order", "id")
        )
        by_id = {brand.id: brand for brand in ordered}

        unknown = [i for i in brand_ids if i not in by_id]
        if unknown:
            raise ValidationError({
                "brand_ids": f"Unknown or inactive brand(s): {unknown}."
            })

        wanted = set(brand_ids)
        positions = [
            index for index, brand in enumerate(ordered)
            if brand.id in wanted
        ]
        for index, brand_id in zip(positions, brand_ids):
            ordered[index] = by_id[brand_id]

        BrandService._renumber(ordered, user)

        return [by_id[brand_id] for brand_id in brand_ids]

    @staticmethod
    def _renumber(ordered, user):
        """Number `ordered` 1..N, saving only the brands that change."""
        now = timezone.now()
        changed = []
        for number, brand in enumerate(ordered, start=1):
            if brand.display_order != number:
                brand.display_order = number
                brand.updated_by = user
                brand.updated_at = now
                changed.append(brand)

        if changed:
            Brand.objects.bulk_update(
                changed,
                ["display_order", "updated_by", "updated_at"],
            )

    @staticmethod
    @transaction.atomic
    def delete_brand(*, instance, user):
        """Delete a brand and close the gap it leaves in the order.

        The remaining active brands are renumbered 1..N in their current
        order, which also repairs gaps and duplicates stored earlier.
        """
        instance.delete()

        ordered = list(
            Brand.objects
            .select_for_update()
            .filter(is_active=True, deleted_at__isnull=True)
            .order_by("display_order", "id")
        )
        BrandService._renumber(ordered, user)

    @staticmethod
    @transaction.atomic
    def set_active(*, instance, is_active, user):
        """Activate or deactivate a brand, keeping the order continuous.

        The other active brands are renumbered 1..N first. A brand being
        activated is then placed last; a deactivated one keeps its old
        number, which means nothing until it is activated again.
        """
        brand = Brand.objects.select_for_update().get(pk=instance.pk)
        if brand.is_active == is_active:
            return brand

        others = list(
            Brand.objects
            .select_for_update()
            .filter(is_active=True, deleted_at__isnull=True)
            .exclude(pk=brand.pk)
            .order_by("display_order", "id")
        )
        BrandService._renumber(others, user)

        brand.is_active = is_active
        if is_active:
            brand.display_order = len(others) + 1
        brand.updated_by = user
        brand.updated_at = timezone.now()
        brand.save(update_fields=[
            "is_active", "display_order", "updated_by", "updated_at",
        ])
        return brand
