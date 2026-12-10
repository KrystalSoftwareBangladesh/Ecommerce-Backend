# product_api/services/attribute_import.py
"""
Import product attributes from the ``Key: Value`` bullets of legacy
``short_description`` HTML (``<li>RAM: 8GB DDR4</li>``).

The import is additive and idempotent: it only adds values a product does
not have yet, never removes one, and never changes ``short_description``.
Attributes it creates are specification-only (``is_filterable=False``) so
nothing becomes a storefront filter before it has been reviewed.
"""
import html
import re
from collections import Counter, defaultdict

from django.db import transaction

from product_api.models import (
    Attribute, AttributeValue, ProductAttributeValue
)
from product_api.models.attribute import normalize_attribute_value
from product_api.services.attribute import get_or_create_attribute_value


_LIST_ITEM = re.compile(
    r"<li\b[^>]*>(.*?)</li\s*>", re.IGNORECASE | re.DOTALL
)
_TAG = re.compile(r"<[^>]+>")
_WHITESPACE = re.compile(r"\s+")

MAX_KEY_LENGTH = 40
MAX_KEY_WORDS = 5
MAX_VALUE_LENGTH = 255

# Normalized key -> attribute name. Merges spelling variants and fixes the
# casing of acronyms. A key not listed keeps its most common spelling.
KEY_ALIASES = {
    "ram": "RAM",
    "ramtype": "RAM Type",
    "ramsize": "RAM Size",
    "cpu": "CPU",
    "gpu": "GPU",
    "ssd": "SSD",
    "hdd": "HDD",
    "psu": "PSU",
    "tdp": "TDP",
    "rpm": "RPM",
    "usb": "USB",
    "lan": "LAN",
    "wifi": "Wi-Fi",
    "supportedcpu": "Supported CPU",
    "supportedram": "Supported RAM",
    "supportedmemory": "Supported Memory",
    "os": "Operating System",
    "operatingsystem": "Operating System",
    "color": "Color",
    "colour": "Color",
    "colors": "Color",
    "colours": "Color",
    "dimension": "Dimensions",
    "dimensions": "Dimensions",
    "size": "Size",
    "screensize": "Screen Size",
    "displaysize": "Screen Size",
    "weight": "Weight",
    "warranty": "Warranty",
}

# Keys that duplicate a dedicated product field (name, brand, SKU) or are
# commerce data the catalogue owns elsewhere (price, stock). Never imported.
SKIPPED_KEYS = frozenset({
    "model", "modelname", "modelno", "modelnumber", "mpn",
    "brand", "brandname", "sku",
    "price", "regularprice", "saleprice", "offerprice", "specialprice",
    "discount", "stock", "availability",
})

EMPTY_VALUES = frozenset({
    "", "na", "n/a", "none", "null", "nil", "-", "--", "notavailable",
    "notapplicable",
})


def clean_text(fragment):
    """Strip tags, unescape entities and collapse whitespace."""
    text = html.unescape(_TAG.sub(" ", fragment or ""))
    return _WHITESPACE.sub(" ", text.replace("\xa0", " ")).strip()


def attribute_key(name):
    """Matching key for an attribute name (same rules as values)."""
    return normalize_attribute_value(name)


def canonical_attribute_key(name):
    """
    Key of the attribute a raw key belongs to, after aliases: "Dimension"
    and "Dimensions" both resolve to the key of "Dimensions", so they share
    one attribute instead of two attributes with the same name.
    """
    norm_key = attribute_key(name)
    if norm_key in KEY_ALIASES:
        return attribute_key(KEY_ALIASES[norm_key])
    return norm_key


def extract_short_description_pairs(short_description):
    """
    ``(key, value)`` pairs from the ``<li>Key: Value</li>`` items of
    ``short_description``, in order. Items without a colon are ignored;
    a value keeps any later colons ("RAM: 8GB, Storage: 512GB").
    """
    pairs = []
    for item in _LIST_ITEM.findall(short_description or ""):
        text = clean_text(item)
        if ":" not in text:
            continue
        key, value = text.split(":", 1)
        key = key.strip(" -*•")
        value = value.strip()
        if key and value:
            pairs.append((key, value))
    return pairs


def skip_reason(key, value):
    """Why a pair is not imported, or ``None`` to import it."""
    norm_key = attribute_key(key)
    if not norm_key or not any(ch.isalpha() for ch in key):
        return "invalid_key"
    if len(key) > MAX_KEY_LENGTH or len(key.split()) > MAX_KEY_WORDS:
        return "long_key"
    if norm_key in SKIPPED_KEYS:
        return "skipped_key"
    if normalize_attribute_value(value) in EMPTY_VALUES:
        return "empty_value"
    if len(value) > MAX_VALUE_LENGTH:
        return "long_value"
    return None


def choose_attribute_name(norm_key, spellings):
    """Alias name, else the most common spelling (first letter upper)."""
    for spelling in spellings:
        alias = KEY_ALIASES.get(attribute_key(spelling))
        if alias is not None:
            return alias
    name = spellings.most_common(1)[0][0]
    return name[:1].upper() + name[1:]


class ShortDescriptionAttributeImport:
    """
    Two passes over products: ``collect`` parses every short description
    and counts keys; ``apply`` creates attributes, values and links.

    With ``dry_run`` nothing is written; the same counters are filled so
    the report shows what a real run would do.
    """

    def __init__(self, *, dry_run=False, min_products=1):
        self.dry_run = dry_run
        self.min_products = max(1, min_products)
        self.product_pairs = {}
        self.key_spellings = defaultdict(Counter)
        self.key_products = Counter()
        self.key_values = defaultdict(Counter)
        self.skipped = Counter()
        self.skipped_keys = defaultdict(Counter)
        self.products_seen = 0
        self.products_without_pairs = 0
        self.stats = Counter()
        self._attributes = None
        self._values = {}

    # ── pass 1 ─────────────────────────────────────────────────────────

    def collect(self, product_id, short_description):
        self.products_seen += 1
        kept = []
        seen = set()
        for key, value in extract_short_description_pairs(short_description):
            reason = skip_reason(key, value)
            if reason:
                self.skipped[reason] += 1
                self.skipped_keys[reason][key] += 1
                continue
            norm_key = canonical_attribute_key(key)
            marker = (norm_key, normalize_attribute_value(value))
            if marker in seen:
                continue
            seen.add(marker)
            self.key_spellings[norm_key][key] += 1
            self.key_values[norm_key][value] += 1
            kept.append((norm_key, value))
        if kept:
            self.product_pairs[product_id] = kept
            for norm_key in {k for k, _ in kept}:
                self.key_products[norm_key] += 1
        else:
            self.products_without_pairs += 1

    def is_imported(self, norm_key):
        """Keys used by fewer than ``min_products`` products are skipped."""
        return self.key_products[norm_key] >= self.min_products

    def attribute_names(self):
        return {
            norm_key: choose_attribute_name(norm_key, spellings)
            for norm_key, spellings in self.key_spellings.items()
        }

    # ── pass 2 ─────────────────────────────────────────────────────────

    def _load_attributes(self):
        self._attributes = {
            attribute_key(attribute.name): attribute
            for attribute in Attribute.objects.filter(
                deleted_at__isnull=True
            )
        }
        for value in AttributeValue.objects.filter(
            deleted_at__isnull=True,
            attribute__deleted_at__isnull=True,
        ).only("id", "attribute_id", "normalized_value"):
            self._values[(value.attribute_id, value.normalized_value)] = (
                value
            )

    def _attribute_for(self, norm_key, name):
        attribute = self._attributes.get(norm_key)
        if attribute is not None:
            return attribute
        if not self.dry_run:
            # Backstop for the case-insensitive unique name constraint.
            attribute = Attribute.objects.filter(
                name__iexact=name, deleted_at__isnull=True
            ).first()
            if attribute is not None:
                self._attributes[norm_key] = attribute
                return attribute
        self.stats["attributes_created"] += 1
        if self.dry_run:
            attribute = Attribute(name=name, is_filterable=False)
            attribute.pk = -len(self._attributes) - 1
        else:
            attribute = Attribute.objects.create(
                name=name, is_filterable=False
            )
        self._attributes[norm_key] = attribute
        return attribute

    def _value_for(self, attribute, value):
        cache_key = (attribute.pk, normalize_attribute_value(value))
        cached = self._values.get(cache_key)
        if cached is not None:
            return cached
        self.stats["values_created"] += 1
        if self.dry_run:
            cached = AttributeValue(attribute=attribute, value=value)
            cached.pk = -len(self._values) - 1
        else:
            cached, _ = get_or_create_attribute_value(
                attribute=attribute, value=value
            )
        self._values[cache_key] = cached
        return cached

    def apply(self, batch_size=500):
        """Create attributes, values and missing product links."""
        if self._attributes is None:
            self._load_attributes()
        names = self.attribute_names()
        product_ids = list(self.product_pairs)
        for start in range(0, len(product_ids), batch_size):
            batch = product_ids[start:start + batch_size]
            existing = set(
                ProductAttributeValue.objects.filter(
                    product_id__in=batch
                ).values_list("product_id", "value_id")
            )
            for product_id in batch:
                self._apply_product(product_id, names, existing)

    def _apply_product(self, product_id, names, existing):
        with transaction.atomic():
            new_links = []
            for norm_key, value in self.product_pairs[product_id]:
                if not self.is_imported(norm_key):
                    self.stats["pairs_below_min_products"] += 1
                    continue
                attribute = self._attribute_for(norm_key, names[norm_key])
                attribute_value = self._value_for(attribute, value)
                link = (product_id, attribute_value.pk)
                if link in existing:
                    self.stats["links_existing"] += 1
                    continue
                existing.add(link)
                new_links.append(attribute_value)
            self.stats["links_created"] += len(new_links)
            if new_links:
                self.stats["products_updated"] += 1
            if new_links and not self.dry_run:
                ProductAttributeValue.objects.bulk_create(
                    [
                        ProductAttributeValue(
                            product_id=product_id, value=attribute_value
                        )
                        for attribute_value in new_links
                    ],
                    ignore_conflicts=True,
                )

    # ── report ─────────────────────────────────────────────────────────

    def report_rows(self, samples=5):
        """One row per attribute key, most used first."""
        names = self.attribute_names()
        rows = []
        for norm_key, products in self.key_products.most_common():
            values = self.key_values[norm_key]
            spellings = self.key_spellings[norm_key]
            rows.append({
                "attribute": names[norm_key],
                "imported": "yes" if self.is_imported(norm_key) else "no",
                "products": products,
                "distinct_values": len(
                    {normalize_attribute_value(v) for v in values}
                ),
                "key_spellings": " | ".join(
                    s for s, _ in spellings.most_common()
                ),
                "sample_values": " | ".join(
                    v for v, _ in values.most_common(samples)
                ),
            })
        return rows
