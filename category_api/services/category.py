import json
import io
from typing import List, Dict, Any

import pandas as pd
from django.db import transaction
from django.db.models import Max, Min
from rest_framework.exceptions import ValidationError

from category_api.models import Category
from product_api.models import Product
from product_api.services.pricing import effective_price_expression
from blog_api.models import BlogPost
from supplier_api.models import Supplier


class CategoryImportService:
    """Service for importing categories from various file formats."""

    REQUIRED_FIELDS = {'name'}
    OPTIONAL_FIELDS = {'description', 'parent_id', 'slug'}
    ALL_FIELDS = REQUIRED_FIELDS | OPTIONAL_FIELDS

    @staticmethod
    def import_from_json(file_content: bytes, user=None) -> Dict[str, Any]:
        """
        Import categories from JSON file.

        Supports both flat and nested (hierarchical) formats:

        Flat format:
        [
            {"name": "Electronics", "description": "...", "parent_id": null},
            {"name": "Phones", "description": "...", "parent_id": 1}
        ]

        Nested format (with children):
        [
            {
                "name": "Electronics",
                "description": "...",
                "children": [
                    {
                        "name": "Phones",
                        "description": "...",
                        "children": []
                    }
                ]
            }
        ]
        """
        try:
            data = json.loads(file_content.decode('utf-8'))
            if not isinstance(data, list):
                raise ValidationError("JSON must contain an array of objects")

            # Check if data has nested structure (children key)
            if CategoryImportService._has_nested_structure(data):
                return CategoryImportService._process_nested_categories(
                    data, user
                )
            else:
                return CategoryImportService._process_categories(data, user)
        except json.JSONDecodeError:
            raise ValidationError("Invalid JSON format")

    @staticmethod
    def import_from_csv(file_content: bytes, user=None) -> Dict[str, Any]:
        """
        Import categories from CSV file.

        Expected format:
        name,description,parent_id
        Electronics,Electronics devices,
        Phones,Mobile phones,1
        """
        try:
            csv_string = file_content.decode('utf-8')
            df = pd.read_csv(io.StringIO(csv_string))
            data = df.fillna(None).to_dict('records')
            return CategoryImportService._process_categories(data, user)
        except Exception:
            raise ValidationError("Invalid CSV format")

    @staticmethod
    def import_from_xlsx(file_content: bytes, user=None) -> Dict[str, Any]:
        """
        Import categories from XLSX file.

        Expected format (same as CSV):
        name | description | parent_id
        Electronics | Electronics devices |
        Phones | Mobile phones | 1
        """
        try:
            bytes_io = io.BytesIO(file_content)
            df = pd.read_excel(bytes_io, engine='openpyxl')
            data = df.fillna(None).to_dict('records')
            return CategoryImportService._process_categories(data, user)
        except Exception:
            raise ValidationError("Invalid XLSX format")

    @staticmethod
    def _process_categories(
        data: List[Dict[str, Any]],
        user=None
    ) -> Dict[str, Any]:
        """
        Process and validate categories before insertion.

        Returns:
            Dict with 'success', 'created', 'errors' keys
        """
        if not isinstance(data, list):
            raise ValidationError("Data must be a list of category objects")

        if not data:
            raise ValidationError("No categories provided")

        created_count = 0
        errors = []
        # Track created categories by name for parent linking
        category_map = {}

        with transaction.atomic():
            for idx, row in enumerate(data, 1):
                try:
                    # Validate required fields
                    if not isinstance(row, dict):
                        errors.append(
                            f"Row {idx}: Record must be an object/dictionary"
                        )
                        continue

                    name = (
                        row.get('name', '').strip()
                        if row.get('name')
                        else None
                    )
                    if not name:
                        errors.append(f"Row {idx}: 'name' field is required")
                        continue

                    # Build category data
                    category_data = {
                        'name': name,
                        'description': (
                            row.get('description', '').strip()
                            if row.get('description')
                            else ''
                        ),
                        'is_active': row.get('is_active', True),
                    }

                    # Handle parent category
                    parent_id = row.get('parent_id')
                    parent_name = row.get('parent_name')

                    if parent_id:
                        try:
                            parent = Category.objects.get(id=int(parent_id))
                            category_data['parent'] = parent
                        except Category.DoesNotExist:
                            errors.append(
                                f"Row {idx}: Parent category with id "
                                f"{parent_id} not found"
                            )
                            continue
                        except (ValueError, TypeError):
                            errors.append(
                                f"Row {idx}: Invalid parent_id value "
                                f"'{parent_id}'"
                            )
                            continue

                    elif parent_name:
                        if parent_name in category_map:
                            category_data['parent'] = category_map[parent_name]
                        else:
                            try:
                                parent = Category.objects.get(name=parent_name)
                                category_data['parent'] = parent
                            except Category.DoesNotExist:
                                errors.append(
                                    f"Row {idx}: Parent category "
                                    f"'{parent_name}' not found"
                                )
                                continue

                    # Set audit fields
                    if user:
                        category_data['created_by'] = user
                        category_data['updated_by'] = user

                    # Create category
                    category = Category.objects.create(**category_data)
                    category_map[name] = category
                    created_count += 1

                except Exception as e:
                    errors.append(f"Row {idx}: {str(e)}")

        return {
            'success': len(errors) == 0,
            'created': created_count,
            'errors': errors,
        }

    @staticmethod
    def _has_nested_structure(data: List[Dict[str, Any]]) -> bool:
        """
        Check if data has 'children' key indicating nested structure.

        Args:
            data: List of category dictionaries

        Returns:
            True if any item has 'children' key, False otherwise
        """
        for item in data:
            if isinstance(item, dict) and 'children' in item:
                return True
        return False

    @staticmethod
    def _process_nested_categories(
        data: List[Dict[str, Any]],
        user=None
    ) -> Dict[str, Any]:
        """
        Process categories with nested hierarchical structure (children).

        Args:
            data: List of root category objects
            user: User performing the import

        Returns:
            Dict with 'success', 'created', 'errors', 'created_categories' keys
        """
        if not isinstance(data, list):
            raise ValidationError("Data must be a list of category objects")

        if not data:
            raise ValidationError("No categories provided")

        created_count = 0
        errors = []
        created_categories = []

        with transaction.atomic():
            for idx, root_item in enumerate(data, 1):
                try:
                    if not isinstance(root_item, dict):
                        errors.append(
                            f"Item {idx}: Record must be an object/dictionary"
                        )
                        continue

                    # Process root category and its nested children
                    count, paths = (
                        CategoryImportService._process_category_recursive(
                            root_item,
                            parent_category=None,
                            user=user,
                            path="",
                            errors=errors
                        )
                    )
                    created_count += count
                    created_categories.extend(paths)

                except Exception as e:
                    errors.append(f"Item {idx}: {str(e)}")

        return {
            'success': len(errors) == 0,
            'created': created_count,
            'errors': errors,
            'created_categories': created_categories,
        }

    @staticmethod
    def _process_category_recursive(
        category_data: Dict[str, Any],
        parent_category: Any = None,
        user=None,
        path: str = "",
        errors: List[str] = None
    ) -> tuple:
        """
        Recursively process category and its children.

        Args:
            category_data: Category object with optional 'children' array
            parent_category: Parent Category instance (None for root)
            user: User performing the import
            path: Current hierarchy path for error messages
            errors: List to collect errors

        Returns:
            Tuple of (count, created_paths) where:
                - count: Number of categories created in this subtree
                - created_paths: List of full paths to created categories
        """
        if errors is None:
            errors = []

        created_count = 0
        created_paths = []

        try:
            if not isinstance(category_data, dict):
                error_msg = (
                    f"Invalid category at {path}: "
                    "Record must be an object/dictionary"
                )
                errors.append(error_msg)
                return 0, []

            # Extract and validate name
            name = (
                category_data.get('name', '').strip()
                if category_data.get('name')
                else None
            )
            if not name:
                error_msg = (
                    f"Invalid category at {path}: 'name' field is required"
                )
                errors.append(error_msg)
                return 0, []

            # Build the hierarchy path
            current_path = f"{path} > {name}" if path else name

            # Build category object
            cat_obj = {
                'name': name,
                'description': (
                    category_data.get('description', '').strip()
                    if category_data.get('description')
                    else ''
                ),
                'is_active': category_data.get('is_active', True),
            }

            # Set parent if exists
            if parent_category:
                cat_obj['parent'] = parent_category

            # Set audit fields
            if user:
                cat_obj['created_by'] = user
                cat_obj['updated_by'] = user

            # Create the category
            category = Category.objects.create(**cat_obj)
            created_count += 1
            created_paths.append(current_path)

            # Process children if they exist
            children = category_data.get('children', [])
            if children and isinstance(children, list):
                for child_data in children:
                    child_count, child_paths = (
                        CategoryImportService._process_category_recursive(
                            child_data,
                            parent_category=category,
                            user=user,
                            path=current_path,
                            errors=errors
                        )
                    )
                    created_count += child_count
                    created_paths.extend(child_paths)

        except Exception as e:
            error_msg = f"Error at {path}: {str(e)}"
            errors.append(error_msg)

        return created_count, created_paths


def get_category_descendant_ids(category):
    """
        Return the given category ID and all descendant
        category IDs.
    """
    category_ids = {category.id}
    pending_ids = [category.id]

    while pending_ids:
        child_ids = set(
            Category.objects.filter(
                parent_id__in=pending_ids,
                deleted_at__isnull=True,
            ).values_list("id", flat=True)
        )

        new_child_ids = child_ids - category_ids

        if not new_child_ids:
            break

        category_ids.update(new_child_ids)
        pending_ids = list(new_child_ids)

    return category_ids


def get_category_price_range(category):
    """
        Return the minimum and maximum selling price of the
        storefront-visible products belonging to the given
        category or any of its descendants.

        Upcoming products are excluded: their price is hidden
        from storefront consumers and must not leak through the
        filter bounds.

        Both values are ``None`` when the category has no
        eligible product.
    """
    category_ids = get_category_descendant_ids(category)

    price_range = Product.objects.filter(
        is_active=True,
        deleted_at__isnull=True,
        is_upcoming=False,
        categories__id__in=category_ids,
    ).aggregate(
        min_price=Min(effective_price_expression()),
        max_price=Max(effective_price_expression()),
    )

    return {
        "category_id": category.id,
        "min_price": price_range["min_price"],
        "max_price": price_range["max_price"],
    }


def get_category_delete_blockers(category, *, ignore_subcategory_ids=()):
    """
    Why ``category`` cannot be deleted right now, as ``{key: message}``.

    An empty dict means it can be deleted. This is the one place the
    delete rule lives; the single delete and the bulk delete both use it.
    A category is blocked while it is:

    - ``featured``: currently a featured category (reported alone, since
      it must be un-featured first);
    - ``products``, ``blog_posts``, ``suppliers``: used by an active one;
    - ``subcategories``: the parent of an active subcategory;
    - ``builder_steps``: mapped to an active System Builder step.

    ``ignore_subcategory_ids`` lets a bulk preview treat subcategories
    that are themselves about to be deleted as already gone.
    """
    if category.is_featured:
        return {
            "featured": (
                "This category is currently featured. "
                "Remove it from featured categories before deleting it."
            )
        }

    blockers = {}

    if Product.objects.filter(
        categories=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists():
        blockers["products"] = (
            "Cannot delete this category because it is "
            "associated with one or more active products."
        )

    if BlogPost.objects.filter(
        categories=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists():
        blockers["blog_posts"] = (
            "Cannot delete this category because it is "
            "associated with one or more active blog posts."
        )

    if Category.objects.filter(
        parent=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exclude(id__in=list(ignore_subcategory_ids)).exists():
        blockers["subcategories"] = (
            "Cannot delete this category because it has "
            "one or more active subcategories."
        )

    if Supplier.objects.filter(
        categories=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists():
        blockers["suppliers"] = (
            "Cannot delete this category because it is "
            "associated with one or more active suppliers."
        )

    # Imported locally to avoid a circular import: system_builder_api's
    # models import category_api.models.Category at module load time.
    from system_builder_api.models import BuilderStepCategory
    if BuilderStepCategory.objects.filter(
        category=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists():
        blockers["builder_steps"] = (
            "Cannot delete this category because it is "
            "mapped to one or more active builder steps."
        )

    return blockers


def delete_category(*, category: Category) -> None:
    """
    Soft-delete a category if it has no active dependencies.

    A category cannot be deleted when it is associated with:
    - Active feature category
    - Active products
    - Active blog posts
    - Active subcategories
    - Active suppliers
    - Active System Builder step mappings

    Raises:
        ValidationError: If the category has active dependencies.
    """
    blockers = get_category_delete_blockers(category)

    if "featured" in blockers:
        raise ValidationError({"detail": blockers["featured"]})
    if blockers:
        raise ValidationError(blockers)

    category.soft_delete()


def _category_depths(category_ids):
    """Number of ancestors of each id, from one read of the parent links."""
    parent_of = dict(Category.objects.values_list("id", "parent_id"))
    depths = {}
    for category_id in category_ids:
        depth, current, seen = 0, parent_of.get(category_id), set()
        while current is not None and current not in seen:
            seen.add(current)
            depth += 1
            current = parent_of.get(current)
        depths[category_id] = depth
    return depths


def bulk_delete_categories(*, ids, dry_run=False):
    """
    Delete several categories under the same rule as a single delete.

    Each category is checked and soft-deleted on its own, so one blocked
    category never blocks the others. Children are handled before their
    parents, so selecting a parent together with all of its deletable
    children deletes both, while a parent with an unselected (or blocked)
    active child stays blocked. With ``dry_run`` nothing is deleted and
    the report shows what would happen.

    Returns ``{"deleted": [...], "skipped": [...], "not_found": [...]}``;
    ``deleted``/``skipped`` hold ``{"id", "name"}`` (skipped adds
    ``reasons``), all in the order the ids were given.
    """
    ids = list(dict.fromkeys(ids))
    found = {
        category.id: category
        for category in Category.objects.filter(
            id__in=ids, deleted_at__isnull=True,
        )
    }
    not_found = [i for i in ids if i not in found]

    depths = _category_depths(list(found))
    processing_order = sorted(found, key=lambda i: (-depths[i], i))

    outcome = {}
    will_delete = set()
    for category_id in processing_order:
        if dry_run:
            category = found[category_id]
            blockers = get_category_delete_blockers(
                category, ignore_subcategory_ids=will_delete,
            )
            if not blockers:
                will_delete.add(category_id)
        else:
            with transaction.atomic():
                category = (
                    Category.objects.select_for_update()
                    .filter(pk=category_id, deleted_at__isnull=True)
                    .first()
                )
                if category is None:
                    not_found.append(category_id)
                    continue
                blockers = get_category_delete_blockers(category)
                if not blockers:
                    category.soft_delete()
        outcome[category_id] = blockers

    deleted, skipped = [], []
    for category_id in ids:
        if category_id not in outcome:
            continue
        entry = {"id": category_id, "name": found[category_id].name}
        if outcome[category_id]:
            skipped.append({**entry, "reasons": outcome[category_id]})
        else:
            deleted.append(entry)

    return {
        "deleted": deleted,
        "skipped": skipped,
        "not_found": [i for i in ids if i in set(not_found)],
    }
