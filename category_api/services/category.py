import json
import io
from typing import List, Dict, Any

import pandas as pd
from django.db import transaction
from django.db.models import Max, Min
from rest_framework.exceptions import ValidationError

from category_api.models import Category
from product_api.models import Product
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
        min_price=Min("current_selling_price"),
        max_price=Max("current_selling_price"),
    )

    return {
        "category_id": category.id,
        "min_price": price_range["min_price"],
        "max_price": price_range["max_price"],
    }


def delete_category(*, category: Category) -> None:
    """
    Soft-delete a category if it has no active dependencies.

    A category cannot be deleted when it is associated with:
    - Active feature category
    - Active products
    - Active blog posts
    - Active subcategories
    - Active suppliers

    Raises:
        ValidationError: If the category has active dependencies.
    """
    if category.is_featured:
        raise ValidationError(
            {
                "detail": (
                    "This category is currently featured. "
                    "Remove it from featured categories before deleting it."
                )
            }
        )

    has_products = Product.objects.filter(
        categories=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists()

    has_blog_posts = BlogPost.objects.filter(
        categories=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists()

    has_subcategories = Category.objects.filter(
        parent=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists()

    has_suppliers = Supplier.objects.filter(
        categories=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists()

    # Imported locally to avoid a circular import: system_builder_api's
    # models import category_api.models.Category at module load time.
    from system_builder_api.models import BuilderStepCategory
    has_builder_step_mappings = BuilderStepCategory.objects.filter(
        category=category,
        is_active=True,
        deleted_at__isnull=True,
    ).exists()

    if (has_products or has_blog_posts or has_subcategories
            or has_suppliers or has_builder_step_mappings):
        errors = {}

        if has_products:
            errors["products"] = (
                "Cannot delete this category because it is "
                "associated with one or more active products."
            )

        if has_blog_posts:
            errors["blog_posts"] = (
                "Cannot delete this category because it is "
                "associated with one or more active blog posts."
            )

        if has_subcategories:
            errors["subcategories"] = (
                "Cannot delete this category because it has "
                "one or more active subcategories."
            )

        if has_suppliers:
            errors["suppliers"] = (
                "Cannot delete this category because it is "
                "associated with one or more active suppliers."
            )

        if has_builder_step_mappings:
            errors["builder_steps"] = (
                "Cannot delete this category because it is "
                "mapped to one or more active builder steps."
            )

        raise ValidationError(errors)

    category.soft_delete()
