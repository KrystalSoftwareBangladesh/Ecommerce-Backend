# Business Rules

Describes the **current implementation**, verified against the code.
Entities are in [domain-model.md](domain-model.md); coding conventions are in
[conventions.md](conventions.md).


## Products

### Product Images

Product images are managed independently from product records and support a reusable gallery workflow.

- A product may have many images.
- Images are uploaded after product creation.
- The first active image becomes the default image.
- Exactly one active image is expected to be marked as default.
- This rule is enforced at the database level via a partial unique constraint and at the service layer for all create, update, and set-default operations.
- Image ordering is managed server-side and remains sequential.
- Soft deletion is used for image removal.
- Replacement updates the stored file while preserving metadata and image identity.

### Image resolution

Pixel dimensions (`width` × `height`) are stored on each `ProductImage` so
resolution-based reads never open the stored file.

- Dimensions are computed from the file whenever the file is written —
  upload, replacement, bulk upload, and optimization — and persisted to the
  model. The EXIF orientation is applied so the stored size matches the
  displayed size.
- An image is **high resolution** when its width or height exceeds 500 px.
- An image is **square** when `width` equals `height`; **ratio mismatch**
  when it is not square.
- The summary counts and the `is_high_resolution` / `is_ratio_mismatch`
  filters are computed from these stored columns (single ORM query), not by
  reading each file.
- Dimensions are not backfilled by migration. `POST
  /api/v1/product-images/recalculate-resolution/` (requires
  `change_productimage`) queues an asynchronous run that recomputes
  width/height for **every** image from its file. The images are split
  into batches of 1000, each processed by a Celery task, so the request
  returns `202` immediately with `run_id`, `queued` and `batches`. Poll
  `GET /api/v1/product-images/recalculate-resolution/status/?run_id=...`
  (same permission) for `total`, `processed`, `updated`, `failed` and
  `completed`. Images whose file cannot be read are counted as `failed`
  and left unchanged. Run counters live in the default cache and expire
  after seven days.

### Image sizes (small and medium)

To keep product grids light on phones, each `ProductImage` also has two
optional derived files (issue #774), `image_small` (longest side 400 px)
and `image_medium` (800 px), as WebP.

- They are created whenever the file is written, in the same place the
  dimensions are computed (upload, replacement, bulk upload, admin,
  optimization). The bulk resolution recalculation does not resize.
- A size is created only when the original is larger than it; otherwise
  the field is empty and clients use `image`. The original is never
  changed.
- A failure to create them is logged and never fails the upload.
  Replacing an image rebuilds them and deletes the old files after the
  commit.
- The product default image and the product image list/detail return
  `image_small` and `image_medium` (absolute URLs or `null`) next to the
  unchanged `image`; the default image also returns the original's
  `width` and `height` so clients can build a `srcset`.
- Existing images are filled by `python manage.py
  generate_product_image_variants` (`--dry-run`, `--limit N`, `--all` to
  rebuild): additive and safe to re-run; it skips images that already
  have a copy or are no larger than 400 px.

### Category slugs

A category is looked up by its slug on its own (detail, update, delete,
mark-as-menu and remove-from-menu by slug, `GET /api/v1/categories/path/?slug=`,
storefront category URLs), so a slug identifies exactly one category
(issue #657).

- Slugs are unique across **all** categories, not per parent, ignoring
  case. Deleted categories keep their slug reserved. The database enforces
  this with the `unique_category_slug_ci` constraint (on `Lower(slug)`),
  which replaced `unique_slug_per_parent`.
- Create and update lowercase a submitted slug and reject one already used
  by another category: `400` with
  `slug: ["This slug is already used by another category."]`. A blank slug
  is generated from the name on create and ignored on update.
- A generated slug is `slugify(name)`, then `-1`, `-2`, … until unique across
  all categories.
- Existing duplicates were renamed once by migration `0013`: in each group
  the oldest category (`created_at`, then id) kept the slug, and every later
  one became `<parent-slug>-<slug>`. When it had no parent, or that slug was
  taken, `-2`, `-3`, … was added. Blank slugs were rebuilt from the name.
  The migration prints every rename. A renamed category's old storefront URL
  no longer resolves; there is no redirect for categories.

### Category counts

`GET /api/v1/categories/counts/?ids=1,2,3` (or `?slugs=...`, issue #798)
returns `product_count` and `subcategory_count` for a batch of categories,
reusing the same `ids`/`slugs` resolution as the `children` action. It is
a separate, narrow endpoint and is never merged into `/categories/`,
`/roots/` or `/children/`, so those stay as lean as they already are; a
caller fetches counts lazily, only for the categories it is currently
showing.

- `product_count` is active, non-deleted products directly linked to the
  category (same definition as the `no_product` filter — exact, not
  descendant-inclusive; see "Category product listing" below for how that
  differs from `price_range`). Because `Product.categories` is
  many-to-many, it is computed with a correlated `Subquery`/
  `Count(distinct=True)`, not a join-based `annotate(Count(...))`, which
  would multiply rows for a product that is also joined elsewhere.
- `subcategory_count` is direct children that are not soft-deleted —
  matching `has_children`'s existing semantics (an inactive-but-not-deleted
  child still counts), not the stricter "active" definition the
  `no_subcategory` filter uses.
- An unknown ID or slug is silently dropped rather than erroring; a
  category with neither products nor subcategories still appears, with
  both counts at `0`. Authenticated only; not in `public_actions`, since
  nothing on the storefront calls it yet.

### Category product listing (descendant-inclusive)

Data migrated from the old WordPress store tagged a product with its
whole category chain (leaf and every ancestor), so browsing any category
in the chain always surfaced the product. The new system tags a product
with only the category/categories chosen at create time, so the product
list filter instead expands the *query* to match: `GET
/api/v1/products/?categories=<id>` (and the `attribute-facets` action,
which shares the same filterset) matches products in that category *or
any of its descendants*, via `ProductFilter.filter_categories` (issue
#905), reusing `get_category_descendant_ids` — the same helper
`price_range` and the brand-by-category lookup already used. Several ids
can be given at once (`?categories=1,2,3`); a product tagged into more
than one of the expanded branches still appears once. An id that does not
resolve to a non-deleted category contributes nothing (not every
product). Matching is done through a `Product.categories.through`
subquery, not a `categories__id__in` join, so it cannot fan out the same
queryset's `reviews`-based `average_rating`/`total_reviews` annotations.

This is deliberately narrower than it sounds: `GET
/api/v1/categories/counts/` (`product_count`) and the `no_product`
category filter stay exact/direct-only (see "Category counts" above) —
they answer "does this exact category have its own products", a
different question from "what shows when a customer browses here". A
parent category can therefore show `product_count: 0` while its product
list (filtered the same way the storefront page uses) returns products
from a subcategory — that is expected, not a bug, until/unless a future
task asks for the two to agree.

### Brand

Brand represents a product manufacturer or brand name.

- Brand name must be unique
- Slug is auto-generated and cannot be updated (SEO safety)
- Brand can be soft-deleted (is_active flag)
- Search available by name and description
- Publicly readable; writes need Django model permissions (issue #975): `add_brand` (create), `change_brand` (update, partial update and `reorder`), `delete_brand` (delete). A signed-in user without them gets 403, a customer included. Existing staff roles need the permissions granted.
- `GET /api/v1/brands/` (list action only) annotates each brand with
  `product_count` — active, non-deleted products currently linked to
  it (issue #911). This is a plain unscoped total, the same precedent
  as `AttributeValueViewSet`'s `product_count` annotation, not a
  disjunctive facet count like `/products/attribute-facets/`: it does
  not change when the admin product list's other filters change.
  `retrieve`/`create`/`update`/`destroy` do not carry the annotation,
  since `BrandDetailSerializer` and
  `BrandCreateUpdateSerializer` never serialize it.
- `GET /api/v1/brands/?no_product=true|false` (issue #981) keeps brands
  with no active, non-deleted product (`true`) or with at least one
  (`false`), the same products `product_count` counts, so the filtered
  rows are exactly those showing 0 items. It is an `Exists` subquery (no
  join) and combines with `is_active`, `search` and `include_inactive`.
- `GET /api/v1/brands/?ordering=` (issue #986) accepts `display_order`
  (the default, with `id`), `name`, `product_count`, `created_at` and
  `id`, each optionally `-`-prefixed and comma-separated for a
  tie-break, e.g. `-product_count,name`. `product_count` is the list's
  own count (active, non-deleted products). Because it is an annotation,
  it is added to the queryset whenever `ordering` names it, so no other
  action fails on it. `name` follows the database collation.
- `GET /api/v1/products/?brands=<id>,<id>,...` additionally accepts
  the sentinel `0` meaning "no brand assigned" (`Product.brand` is a
  nullable FK), combinable with real ids in the same comma-separated
  value, e.g. `?brands=0,3,7` matches unbranded products plus brands 3
  and 7. See `ProductFilter.filter_brands`.

#### Reordering brands

`POST /api/v1/brands/reorder/` (issue #973), JSON body
`{"brand_ids": [3, 1, 2]}`, behind `product_api.change_brand` (the rest of
the brand writes are unchanged: any authenticated user).

- The ids are the requested order of some **active** brands: all of them,
  or a subset such as one admin page. The given brands take the positions
  they already hold, in the requested order; every other brand keeps its
  relative position.
- It runs in one transaction under a row lock: any unknown, inactive or
  deleted id, or a repeated id, rejects the whole request (400) and
  nothing changes.
- Active brands are then numbered `1..N`, so gaps and duplicate
  `display_order` values are repaired as a side effect. Only brands whose
  value changed are written (and stamped `updated_by`/`updated_at`).
- Returns the given brands, in their new order, as `{id, display_order}`.
- It replaces the client sending one `PATCH` per brand to reorder.

#### Activating and deactivating a brand

A brand is deleted for good (below) or set inactive and later active again
(issue #979). `is_active` is not writable through create/update.

- `POST /api/v1/brands/{id}/deactivate/` and `.../activate/` (`change_brand`)
  switch it; repeating one changes nothing. Both renumber the other active
  brands `1..N`; an activated brand is placed last, a deactivated one keeps
  a stale number that means nothing until it is activated.
- An inactive brand is hidden from every reader of active brands: the
  public list, detail, `price-range`, `categories`, brands-by-category, the
  sitemap and the product, bulk and campaign brand pickers. Its products
  keep their brand link and stay on sale.
- `GET /api/v1/brands/` and `/{id}/` with `include_inactive=true` also
  return inactive brands, but only for a user with `view_brand` (ignored
  otherwise); `is_active=true|false` then filters. Update and delete reach
  an inactive brand under their own permissions; a `display_order` sent for
  an inactive brand is ignored.
- `GET /api/v1/brands/summary/` (`view_brand`) returns `total`, `active`
  and `inactive` over all brands, for the admin summary cards, plus
  `with_products` and `without_products` (issue #983): brands with at least
  one active, non-deleted product, or none, the same products as
  `product_count` and the `no_product` filter. They are counted over every
  brand, active or not, so they add up to `total` and `without_products`
  equals the rows of `?include_inactive=true&no_product=true`.

#### Deleting a brand

`DELETE /api/v1/brands/{id}/` (`delete_brand`, issue #977) removes the
brand's row (`Product.brand` is set to null, the products stay) and, in
the same transaction, renumbers the remaining active brands `1..N` in
their current order, so a delete never leaves a gap in `display_order`.
Only brands whose number changes are written. It also repairs gaps and
duplicates stored earlier, like the reorder endpoint.

#### Brand page endpoints

Two public, read-only endpoints (issue #969) give the storefront brand
page (`/brand/<slug>`) the same filters as the category page. `{brand}` is
an id or a slug; an unknown, inactive or deleted brand is a 404.

- `GET /api/v1/brands/{brand}/price-range/` returns `brand_id`,
  `min_price` and `max_price` over the brand's active, non-deleted,
  non-upcoming products, both `null` when none qualify. It shares one
  function, `get_storefront_price_range`, with the category price range
  (`GET /api/v1/categories/{id}/price-range/`), so the two cannot drift.
  Prices are the *effective* price (product discount and live sales
  campaigns applied), the same value the product list, price filter and
  price sort use.
- `GET /api/v1/brands/{brand}/categories/` returns, as a plain
  unpaginated list ordered like the category list, every active category
  that directly holds at least one active product of the brand **plus all
  of their ancestors** (`id`, `name`, `slug`, `parent`). The product
  list's `categories` filter is descendant-inclusive (issue #905), so
  every returned category gives a non-empty
  `?brands=<id>&categories=<category id>` list. Inactive and deleted
  categories are left out.
- `GET /api/v1/products/attribute-facets/?brands=<id>` is scoped to the
  brand, since it shares the product list's filter set.

### Product attributes

Structured, filterable product properties (issue #615). Generic for every
storefront: no attribute or value is seeded.

- An `Attribute` (e.g. "RAM Type") has a `name` (unique among active
  attributes, case-insensitive), a `slug` generated from the name on create
  and **never changed** (filter URLs stay stable), an optional `group`
  (specification section, e.g. "Memory"), `unit`, `is_filterable` and
  `display_order`.
- An `AttributeValue` belongs to one attribute. Two values of the same
  attribute are the same value when they match **ignoring case, spaces,
  hyphens and underscores** ("16GB" = "16 gb" = "16-GB"); other punctuation
  counts ("1.5TB" is not "15TB"). The same text under another attribute is a
  separate value. Its `slug` is generated on create and never changed;
  `numeric_value` is always derived from the value's leading number
  ("3200MHz" -> 3200) and used for natural ordering.
- `POST /api/v1/attribute-values/` is get-or-create: a matching active value
  is returned with 200 instead of creating a duplicate (201 when created).
  Renaming a value onto another existing value is rejected (400).
- Deleting a value, or an attribute, is **blocked (400) while an active
  product uses it**; links held only by inactive products are removed and
  the value/attribute is soft-deleted.
- A product's values are set with `attribute_value_ids` on product
  create/update, which **replaces** the whole set; omitting the field leaves
  it unchanged. Product detail returns `attributes`, grouped per attribute in
  display order.
- Admin endpoints (`/attributes/`, `/attribute-values/`) are guarded by
  Django model permissions (`view_`/`add_`/`change_`/`delete_attribute` and
  `..._attributevalue`).
- **The Django admin cannot delete attributes** (issue #862): `Attribute`,
  `AttributeValue` and `ProductAttributeValue` have no admin delete, bulk
  delete or inline delete box, because the default delete cascades through
  the product links and erases specifications of active products, which
  `delete_attribute`/`delete_attribute_value` refuse to do. Deletion goes
  through the API.

#### Filtering and facets

- `GET /api/v1/products/?attr_<attribute-slug>=<value-slug>,<value-slug>`:
  values of one attribute are **OR**, different attributes are **AND**. An
  unknown attribute or value matches no product.
- `GET /api/v1/products/attribute-facets/` (public, unpaginated) takes the
  same `categories`, `brands`, `search` and `attr_*` parameters as the list,
  so its counts always describe the list's own scope. It returns filterable
  attributes (`is_filterable=True`) and their values with the number of
  matching active products.
- Counts are **disjunctive**: when counting one attribute, that attribute's
  own selection is ignored and every other selection applies, so an
  unselected value of a selected attribute still shows what picking it would
  add. A selected value is always returned (`selected: true`), even with a
  count of 0, so it can be cleared.
- A category's filters are derived from its products' attributes; there is no
  per-category attribute configuration.

#### Importing from `short_description`

`python manage.py import_short_description_attributes` turns the
`<li>Key: Value</li>` bullets of legacy `short_description` HTML into
attributes (service `product_api/services/attribute_import.py`).

- **Additive and idempotent**: it adds only values a product does not have,
  never removes one, and a re-run changes nothing. `short_description` is
  never modified.
- Attributes it creates are **specification-only** (`is_filterable=False`);
  an admin decides later which become storefront filters. An existing
  attribute with the same name (ignoring case, spaces, hyphens, underscores)
  is reused and keeps its settings.
- Key spelling variants merge into one attribute through `KEY_ALIASES`
  (`Ram` and `RAM` → `RAM`); otherwise the most common spelling is used.
- Never imported: keys that duplicate a product field or are commerce data
  owned elsewhere (`Model`, `MPN`, `Brand`, `SKU`, prices, stock), empty or
  `N/A` values, keys over 40 characters or 5 words, values over 255
  characters.
- Values are imported as written; a value holding several facts
  (`IPS, 75Hz, 5ms`) stays one value. Splitting such values into separate
  filterable attributes is a later, per-category step.
- Options: `--dry-run` (write nothing), `--report <csv>` (one row per
  attribute: imported, products, distinct values, key spellings, samples),
  `--category <id>`, `--limit <n>`, `--min-products <n>` (skip keys used by
  fewer than N products; default 1, every key).

### Products overview

`GET /api/v1/products/reports/overview/` (issue #914) gives the admin products page and the admin dashboard their catalog figures. It requires `product_api.view_product` and always covers the whole catalog (active, non-deleted products); it does not follow list filters. No figure uses stock, because stock is not tracked in real time.

- `total`, and `new_last_30_days` by `created_at`.
- `available`: not manually out of stock and not upcoming. `out_of_stock` counts the manual `is_out_of_stock` flag only; `upcoming` counts `is_upcoming`. A product can be in more than one of these, so they do not add up to `total`.
- `zero_price`: price 0, upcoming products excluded, the same rule as the `is_zero` list filter, so a hidden upcoming price is never probed.
- `needs_attention`: products missing an active image, a non-deleted category or a brand, with the three counts that make it up (`no_image`, `no_category`, `no_brand`); a product missing several counts once in `needs_attention`.
- `no_warranty` (issue #924): active products with an empty warranty, the same rule as `?has_warranty=false`, so the count equals that filtered list. It is reported on its own and is deliberately not part of `needs_attention`: almost every product has no warranty yet, so including it would hide the other problems.
- Figures from other apps are `null` unless the caller also holds that app's view permission: `pending_reviews` (`review_api.view_review`, active reviews awaiting moderation), `unanswered_questions` (`product_question_api.view_productquestion`, `PENDING` questions) and `best_seller_30d` (`sale_api.view_sale`, the top product by units sold in 30 days, cancelled and returned orders excluded, `null` when nothing sold).

The product list has matching filters (issue #916) so the admin can open exactly those products: `?has_image=false` (no active, non-deleted image) and `?has_category=false` (no non-deleted category); `true` gives the opposite and an absent parameter leaves the list alone. A missing brand is the existing `?brands=0`. The overview and the filters share one definition (`product_has_image`, `product_has_category`), so a card count equals its filtered list.

### Product warranty

`Product.warranty` (issue #920) is short free text (at most 100 characters, trimmed), such as "1 Year". Empty means the product has no warranty information, and every existing product starts empty (no data migration). It is a plain field, not a managed list or a foreign key, and it is separate from the optional "Warranty" attribute, which is left unchanged.

It is returned as a string in the product list and detail responses, accepted on product create and update (an empty string clears it; a partial update that leaves it out keeps it) and written under the existing `change_product` / `add_product` permissions. The product list filter `?has_warranty=true|false` lists products with or without it.

### Bulk brand change

`POST /api/v1/products/bulk-update-brand/` (issue #918) sets the brand of 1-100 products at once, or clears it when `brand` is `null` (the field is required; omitting it is a 400). It requires `product_api.change_product`, the same permission as editing one product.

- All-or-nothing: an unknown or soft-deleted product, an unknown or inactive brand, or more than 100 ids returns 400 and changes nothing. Duplicate ids count once.
- A product that already has the target brand is listed under `unchanged` and is not rewritten, so its `updated_at` and `updated_by` stay as they were.
- `dry_run: true` returns the same report (`to_change` with each product's current brand, `unchanged`, `updated: 0`) and writes nothing, for the admin's confirmation step.
- The changed rows are written in one query in one transaction, setting `brand`, `updated_by` and `updated_at` together.

### Bulk warranty change

`POST /api/v1/products/bulk-update-warranty/` (issue #922) sets the warranty text of 1-100 products at once, or clears it when `warranty` is an empty string (the field is required, so omitting it is a 400 and never clears by accident). Selection is by explicit ids. It needs `product_api.change_product`, the same as editing one product.

- All-or-nothing, like the bulk brand change: an unknown or soft-deleted product, a warranty over 100 characters, or more than 100 ids returns 400 and changes nothing. The text is trimmed; duplicate ids count once.
- A product that already has the target value is listed under `unchanged` and is not rewritten, so its `updated_at` and `updated_by` stay as they were.
- `dry_run: true` returns the same report (`to_change` with each product's current warranty, `unchanged`, `updated: 0`) and writes nothing.
- The changed rows are written in one query in one transaction, setting `warranty`, `updated_by` and `updated_at` together.

### Product price history (not in the API)

`ProductPriceHistory` records every price change (price, time and the
staff member who made it). It is internal audit data (issue #942), so no
product endpoint returns it: `GET /api/v1/products/{id}/` has no
`price_histories` field for anyone, staff included, and the list never
had it. Recording is unchanged (every price change on create/update
writes a history row, visible in the Django admin); only the read was
removed. No permission governs it.

### Product discount prices

Issue #955. A product can carry one discount, as a flat amount or a
percentage, permanent or scheduled. `current_selling_price` stays the
**regular** price; the price a customer sees and pays is the **effective
price**, worked out by the backend on every request.

**Data.** `Product.discount_type` (`FLAT` / `PERCENTAGE`, empty = no
discount), `discount_value`, and optional `discount_starts_at` /
`discount_ends_at`. A discount with no dates is *permanent*; a *scheduled*
one has both dates, and the end must be after the start. Times are stored
in UTC like every other timestamp; the admin form sends the browser's
local time with its offset. Nothing about a discount is ever written to the
price history, which records only changes to the regular price.

**Effective price.** One rule, in `product_api/services/pricing.py`
(a Python function for single products and a matching database expression
for sorting, filters and ranges):

- The discount applies when it is set, `starts_at <= now < ends_at` (a
  missing date is open on that side), the product is not upcoming and not
  flagged out of stock.
- Flat: `price - value`. Percentage: `price - price * value / 100`. The
  result is rounded to 2 decimals, half up.
- If the result is not above 0 or not below the regular price (for example
  staff lowered the regular price under a flat amount), the discount is
  treated as not applying and the product sells at its regular price. It is
  never an error at checkout.
- Expiry needs no background job: the clock is checked on every request, so
  a discount ends exactly at its end time.

**Limits when setting.** A percentage is above 0 and below 100. A flat
amount is above 0 and below the current regular price. A product that is
upcoming or out of stock cannot be given a discount (400). A discount is
per product, never per variant, and applies to every customer.

**Keeping the flags honest.** If a discounted product is later flagged
upcoming or out of stock, the stored discount is kept but not applied or
shown; clearing the flag brings it back if it has not expired.

**Where the effective price is used.** Product list and detail
(`effective_price`, `discount_percent`, `discount_ends_at`, `is_on_sale`
next to the unchanged `current_selling_price`), the cart (lines and
subtotal), checkout validation and order creation, the shipping free-shipping
threshold subtotal, the category price range, price sorting, System Builder
lists, the customer activity report and the price watch comparison. The
`is_zero` filter and the products overview's zero-price count stay on the
regular price: they are data-quality checks. `discount_percent` is the saving
as a whole percent, rounded down. For a consumer who cannot see an upcoming
product's price (see [Upcoming products](#upcoming-products-price-hidden)),
`effective_price`, `discount_percent`, `discount_ends_at` and `is_on_sale`
carry nothing.

**Orders.** `SaleItem.unit_price` is the price actually paid (the effective
price when the order was placed) and the new nullable
`SaleItem.original_unit_price` is the regular price at that moment, recorded
on every storefront order line (equal to `unit_price` when nothing was
discounted). Order totals, `discount_amount` (reserved for order-level
discounts) and accounting are unchanged and use the paid price. Orders placed
before this feature, and staff-created orders, have no original price. The invoice shows the original
price struck through and a "You saved" line when an item has one, as
information only. Staff replacing the items of an existing order supply their
own prices and drop the original.

**Campaigns.** A live [sales campaign](#sales-campaigns) takes priority over
a product's own discount (campaign price, then own discount, then regular
price). The rules above are unchanged for products outside a live campaign.

**Who can change it.** Only holders of the new
`product_api.set_product_discount` permission, through dedicated endpoints;
the normal product create/update ignores the discount fields.
`GET /api/v1/products/{id}/` returns the raw discount settings
(`discount_type`, `discount_value`, `discount_starts_at`,
`discount_ends_at`) only to such a user, so a scheduled sale is never
revealed early.

- `PUT /api/v1/products/{id}/discount/` sets or replaces it;
  `DELETE` on the same URL removes it.
- `POST /api/v1/products/bulk-set-discount/` and `.../bulk-remove-discount/`
  take 1-100 product ids and optional `dry_run`. They are all-or-nothing in
  one transaction; any product that cannot take the change makes the request
  a 400 whose `errors.blocked` lists each product with its `reason`
  (`UPCOMING`, `OUT_OF_STOCK`, `AMOUNT_NOT_BELOW_PRICE`, `NO_EFFECT`), and
  `dry_run` returns the same report as a 200 without writing. Bulk remove
  lists products without a discount under `unchanged`.
- `GET /api/v1/products/?on_sale=true|false` filters by whether a discount is
  applying now.

### Upcoming products (price hidden)

`Product.is_upcoming` (issue #803) marks an upcoming product: it is
listed and viewable like any other product, but its price must not be
displayed and it cannot be purchased yet. The price is kept on the
model for staff and is simply never sent to storefront API consumers.

Price visibility rule: **you can see an upcoming product's price iff
you can set it** (`product_api.change_product`). For every other
consumer, `current_selling_price` is serialized as `null` on `GET
/api/v1/products/` and `GET /api/v1/products/{id}/`.
The product create/update endpoints (permission-gated) keep accepting
and returning the real price. To keep the price from leaking through
derived data, `GET /api/v1/categories/{id}/price-range/` excludes
upcoming products from its min/max.

Sorting must not leak it either (issue #817): for a consumer who cannot
see the price, `?ordering=price_low` and `price_high` place upcoming
products after every priced product, in both directions, ordered by id
only (never by their price). A user who can see the price gets the plain
price sort. One helper, `product_api.utils.price_visibility.
can_see_upcoming_prices`, holds the rule for the serializers and the sort.

The `is_zero` filter must not leak it either (issue #871): for a consumer who cannot see the price, `is_zero` only ever matches non-upcoming products (`is_zero=true` never returns an upcoming product, `is_zero=false` never excludes one), so `?is_upcoming=true&is_zero=true` reveals nothing. A user holding `change_product` keeps the true filter.

#### Price filter (`min_price`, `max_price`)

`GET /api/v1/products/` (and `attribute-facets/`, which shares the filter set) takes `min_price` and `max_price` (issue #971), the storefront price slider's bounds. They match the category and brand price-range endpoints, so the slider ends and the results agree: filtering by a range's own `min_price` and `max_price` returns every product that range covered.

- The comparison is on the *effective* price (the product's own discount and any live campaign applied), never the regular price, through `effective_price_expression()`, the same value the price sort and `get_storefront_price_range` use.
- Bounds are inclusive (`>=` min, `<=` max), optional and independent; a blank value is ignored. A non-numeric, non-finite or negative value is a `400`.
- For a consumer who cannot see upcoming prices, an active price filter leaves upcoming products out (same principle as `is_zero`, #871, and the price sort, #817), so a hidden price cannot be inferred from which bound includes the product. A user holding `product_api.change_product` filters on the true value.
- It combines (AND) with every other list filter (`brands`, `categories`, `campaign`, `on_sale`, ...). The camelCase `minPrice`/`maxPrice` some storefronts also send are not read.

Enforced at two points (mirroring
[Manual out-of-stock override](#manual-out-of-stock-override)):

- `POST /api/v1/cart/items/`: an upcoming product is a readable,
  customer-facing error — "This product is not available for purchase
  yet."
- Checkout validation and order confirmation
  (`checkout_api.services._validate_products`) reject a cart whose
  product was flagged upcoming after it was added, with "Product
  '<name>' is not available for purchase yet."

An upcoming product appears everywhere a normal product does —
category/search listings, product detail, related products, offers,
new arrivals — shown with a "Coming soon" treatment instead of a
price. The one exception is System Builder step eligible-product
lists (`system_builder_api`), which never include upcoming products,
since every builder selection must be purchasable.

Exposed on `GET /api/v1/products/` and `GET /api/v1/products/{id}/`;
settable via the product create/update endpoints; filterable with
`?is_upcoming=true/false` on the product list. When both
`is_out_of_stock` and `is_upcoming` are set, the out-of-stock
condition is reported first.

---

### Product price history endpoint

Staff read the price changes of one product through
`GET /api/v1/products/{id or slug}/price-history/` (issue #944), behind
the existing `product_api.view_product` permission (no new permission).
The response is paginated, newest first, one row per recorded change:
`id`, `price`, `changed_at` and `changed_by` (the staff member's name,
or `null` for a change with no user). It is read-only; rows are still
written only when a price changes on product create/update. The
product detail response does not carry the history.

## Product reviews

- A customer reviews a product with `POST /api/v1/reviews/` (`product`,
  `rating` 1-5, `title`, `body`; authenticated). Every new or edited review
  is `PENDING` until moderated. One non-rejected review per user per
  product; a second is `400 "You have already reviewed this product."`.
- **Only a user who has ordered the product may review it.** A qualifying
  order is an active `Sale` of the user's customer profile, from any
  channel, in any status except `CANCELLED` or `RETURNED` (so `PENDING`
  onward), containing a variant of the product. There is no bypass for
  Owner/Staff accounts. Otherwise create is `400 "Only customers who have
  ordered this product can review it."`. A review created under this rule
  is stored with `is_verified_purchase=True`. Reviews that existed before
  the rule are left as they are.
- `GET /api/v1/products/{id}/review-eligibility/` (authenticated) returns
  `{can_review, reason}`, `reason` being `ALREADY_REVIEWED`,
  `NOT_PURCHASED` or `null`, so the storefront can hide the review form.
- The storefront reads `GET /api/v1/products/{id}/reviews/` (public):
  approved, active reviews, plus the caller's own pending review when
  authenticated. `GET /api/v1/products/{id}/review-summary/` returns the
  average rating and count over approved, active reviews only.
- Review lists are public, so the author (`created_by`) is exposed as
  `id` and `full_name` only — never email or username.
- **Moderation (admin panel).** `GET /api/v1/reviews/` lists every active
  review in any status (filters `status`, `product`, `rating`, `search`)
  and requires `view_review`; it adds the product, the reviewer's contact
  details and `approved_at`/`approved_by` (`GET /api/v1/reviews/{id}/`
  returns the same shape). `POST .../{id}/approve/`
  requires `approve_review`; `POST .../{id}/reject/` requires
  `reject_review`. A rejected review frees the customer to review again,
  so it cannot be approved while that customer has another non-rejected
  review of the product (`400`). There is no update or delete action in
  the admin panel: `PUT`/`PATCH`/`DELETE` on `/api/v1/reviews/{id}/` are
  `405`, for every role.

---

## Product questions

Product questions and answers (the storefront FAQ) live in
`product_question_api` (issue #628). A `ProductQuestion` belongs to exactly
one product.

### Asking

`POST /api/v1/products/{id}/questions/` is open to everyone:

- A signed-in user asks as themselves; the question shows their full name.
- A guest sends `name` plus an `email` or a `phone` (at least one, both
  allowed). The phone is normalised to one form — spaces, hyphens, dots and
  parentheses removed, an optional leading `+` kept — and must then be 7-15
  digits.
- Asking is throttled: 5 per hour per guest IP, 20 per hour per signed-in
  user. There is no CAPTCHA.

### The guest's account

Every guest question is linked to a user account:

1. an account whose email matches (case-insensitive), else
2. the oldest customer profile whose `phone` equals the normalised phone,
   else
3. a new `CUSTOMER` user with **no usable password** (username = the email,
   or a UUID) and a `WEBSITE` customer profile holding the phone.

An existing account is never changed, and the response is the same whether
an account existed or not. What the guest typed is kept on the question
(`asker_name`, `contact_email`, `contact_phone`) for staff only.

**Phone is not a login credential.** A phone-only guest account cannot sign
in; staff can still contact them. Phone login (with OTP) is out of scope.
`CustomerProfile.phone` is free text and not unique, so existing profiles
stored in another format do not match.

A guest claims an email account through **"forgot password"**, which proves
they own the email. Signup with that email still returns `400`, with a
message pointing to "Forgot password"; signup never takes over an account.

### Visibility

| Status | Storefront |
|---|---|
| `PENDING` | not shown, except to the signed-in asker |
| `PUBLISHED` | shown (always has an answer) |
| `HIDDEN` | not shown |

`GET /api/v1/products/{id}/questions/` returns `PUBLISHED` questions (plus
the signed-in user's own `PENDING` ones), ordered by `display_order`, then
newest. It never returns the asker's account or contact details.

### Staff management

`/api/v1/product-questions/` uses the standard Django model permissions:

| Action | Permission |
|---|---|
| list, retrieve (all statuses, contact details) | `view_productquestion` |
| create a staff FAQ — question and answer, published at once | `add_productquestion` |
| edit (`PATCH`), `answer`, `publish`, `hide` | `change_productquestion` |
| delete (soft delete) | `delete_productquestion` |

`POST .../{id}/answer/` saves the answer and publishes. `publish` needs an
answer (`400` otherwise). A published question's answer cannot be cleared
with `PATCH`; hide it first. No emails are sent for questions or answers.

---

## Authentication

Public registration endpoint (`POST /api/v1/auth/register/`) allows website customers to sign up.

Registration creates:
- User account with email and hashed password
- CustomerProfile with default type "WEBSITE" and the customer's phone

A valid `phone` is required (issue #630; format in
[Phone numbers](#phone-numbers)). It is stored on the profile in its
normalised form. It is contact data only, not a login credential.

Email must be unique. An account created for a guest product question has
no password; signing up with its email returns `400` pointing to "Forgot
password", which sets the password (see [Product questions](#product-questions)).

`POST /api/v1/auth/refresh/` returns `401` for a refresh token whose user no
longer exists (issue #183), instead of an unhandled `500` — `simplejwt`'s own
`TokenRefreshSerializer.validate()` does an unguarded user lookup; this app's
`TokenRefreshSerializer` wraps it and converts a `DoesNotExist` into the same
`AuthenticationFailed` every other invalid-refresh-token case already returns.

---

## Inventory

Inventory changes must be traceable.

Inventory should only change through:

- Purchase
- Sale
- Return
- Adjustment

Never silently modify stock.

Stock on hand counts only active movements (`is_active=True`), the same rule
the reservation logic uses; the restock insight report (issue #874) follows it,
so a deactivated movement never changes the stock it shows.

### Manual out-of-stock override

`Product.is_out_of_stock` (issue #801) is a manual staff override,
independent of the real per-variant stock-tracking system described
under [Storefront orders](#storefront-orders). A variant with no
recorded inventory movement is "untracked" and normally sold
unconditionally — this flag lets staff forcibly stop selling a product
anyway (e.g. discontinued or temporarily unavailable), regardless of
any tracked variant's real stock level. It takes precedence: a
tracked, in-stock variant is still refused if its product is flagged.

Enforced at two points:

- `POST /api/v1/cart/items/` (and the create/update serializer's
  `product` field generally): an inactive product id is still
  rejected as not found (DRF's usual queryset-based behavior), but
  an out-of-stock one is a readable, customer-facing error — "This
  product is currently out of stock." — since, unlike an inactive
  product, it is still shown and can go out of stock while a
  customer is looking at it.
- Checkout validation and order confirmation
  (`checkout_api.services._validate_products`) reject a cart whose
  product was flagged out of stock after it was added, with "Product
  '&lt;name&gt;' is currently out of stock."

Exposed on `GET /api/v1/products/` and `GET /api/v1/products/{id}/`;
settable via the product create/update endpoints.

---

## Purchases

Purchases may:

- Increase inventory
- Create accounting transactions

Inventory and accounting must remain synchronized.

---

## Sales

Sales may:

- Reduce inventory
- Create accounting transactions

Stock must be validated before sale completion.

Every order needs a customer phone (issue #630). A staff-created order
(`POST /api/v1/sales/`, any channel) is refused with `400` on `customer`
when that customer profile has no valid phone. Changing an order's customer
checks the new customer the same way. Other edits to an existing order whose
customer has no phone are still allowed. Storefront orders take the phone
from the shipping address instead (see [Storefront orders](#storefront-orders)).

The sale detail response (`GET /api/v1/sales/{id}/`, and the create,
update and status-update responses) lists its fields explicitly (issue
#635). It never returns the internal `idempotency_key`,
`request_fingerprint`, `deleted_at`, `created_by` or `updated_by`. Each
item's `product_variant` is compact: `id`, `sku`, `name`, `color`, `size`
and the product's name. The shipping address and method are in
`shipping_address_snapshot` / `shipping_method_snapshot`: filled by
storefront checkout, and `{}` on staff-created orders. The billing address
is in `billing_address_snapshot` (issue #637, same keys; see
[Storefront orders](#storefront-orders)). They stay in the
detail response because they are columns on the sale row and cost no extra
query.

`GET /api/v1/sales/summary/` and `GET /api/v1/sales/amount-summary/`
return read-only sales counts and `total_amount` sums grouped by status
for every status (absent statuses report `0` / `0.00`). Both honour the
list endpoint's filters; they are not paginated.

`GET /api/v1/sales/pending-count/` returns the count of active sales in
`PENDING` status as `data.pending_orders`. It is not paginated and does
not honour list filters; soft-deleted (`is_active=False`) sales are
excluded.

`GET /api/v1/sales/reports/performance/` returns order and revenue
totals for a reporting period ending today (`days`, default `90`, max
`365`), compared against the immediately preceding period of equal
duration, plus a day-by-day trend that is zero-filled for dates with no
orders. It honours the `channel`, `customer` and `status` sale filters
(applied identically to both periods) but not `start_date`/`end_date`,
`search` or `ordering`, since `days` already defines the window. A growth
percentage is `null` when the corresponding previous-period value is
zero. Like `amount-summary`, revenue totals every matched status
(including `CANCELLED` and `RETURNED`) unless `status` narrows it; it is
not paginated. `overview.delivered_order_amount` is the sum of
`total_amount` for matched sales in `DELIVERED` status within the
period (`0.00` when none), computed in the same aggregate as the other
overview totals. The response also carries `today_orders` (active sales
dated today, respecting the same filters) and `last_order` (the most
recent active sale's ID, customer name and email, `sale_date`,
`created_at` and `total_amount`, or `null` when there are no sales;
selected by `sale_date` then `id`, newest first).

`GET /api/v1/sales/recent/` returns the 5 most recently placed active
sales (`sale_date` then `id`, newest first), each with `invoice_number`,
`customer_name`, `items` (`id`, `slug`, `name` of the product behind
each sale item — a product with more than one ordered variant appears
once per item), `status` and `total`. It is not paginated and does not
honour list filters.

Available stock is active inventory movements minus active, unexpired
storefront reservations. POS confirmation and storefront reservation both
lock the product variant rows (in primary-key order) before checking it, so
a POS sale cannot take stock reserved for a storefront order and concurrent
sales cannot oversell.

`GET /api/v1/sales/reports/period-counts/` (`view_sale`) returns the
order counts behind the admin orders page's today / this week / this
month cards: `data.today`, `data.week` and `data.month`, each with
`current`, `previous`, `growth_percentage` and the four dates used.
Only active orders that are not `CANCELLED` or `RETURNED` count. Today is
compared with the whole of yesterday; a week (Monday start) and a month
are compared with the *same span so far* of the previous week or month
(Monday to the same weekday; the 1st to the same day, clamped to the
previous month's last day), so an unfinished period is never set against
a finished one. `growth_percentage` is `null` when `previous` is zero.
"Today" is the server date, like the performance report. It honours no
list filters and is not paginated.

`GET /api/v1/sales/reports/monthly-orders/` (`view_sale`, issue #991)
returns the order count per calendar month for the admin analytics bar
chart: the last 12 months including the current, unfinished month, oldest
first, zero-filled, as `data.monthly_trend` (`month` as `YYYY-MM`, `count`)
with `data.period`. Only active orders that are not `CANCELLED` or
`RETURNED` count, by `sale_date`. It takes no parameters and honours no
list filters; months are UTC dates like the other reports.

`GET /api/v1/sales/reports/by-category/` returns the sales amount
grouped by top-level product category for a reporting period ending
today (`days`, default `90`, max `365`). `CANCELLED` and `RETURNED`
sales and soft-deleted sales are excluded. A sale is attributed to the
root of each of its product's category trees (a product in several
categories is counted in each of them), and products without a category
are reported as "Uncategorized"; each row also reports `units_sold`,
the sum of its sale item quantities. Rows are ordered by sales amount
descending. It is not paginated and does not honour the list filters.

`GET /api/v1/sales/reports/by-brand/` is the brand counterpart of
`by-category`, for the same reporting period (`days`, default `90`,
max `365`) and the same exclusions. A product belongs to one brand, so
each sale item is counted once; products without a brand are reported
as "Unbranded". Each row reports `id`, `name`, `slug`, `sales_amount`
and `units_sold`, ordered by sales amount descending. It is not
paginated and does not honour the list filters.

### Storefront orders

API contract: [checkout-api.md](checkout-api.md).

- A product with no active variant is sold through a **default variant**
  created at its first storefront sale (SKU `P-<product id>`, no colour or
  size; `product_api.services.get_or_create_default_variant`). A product
  with several active variants cannot be ordered from the cart (approved
  2026-10-25).
- A variant is **stock-tracked** once it has an active inventory movement
  (`inventory_api.services.is_stock_tracked`). Untracked variants are sold
  without a reservation, never expire and record no movement when
  confirmed; recording opening stock switches the product to the normal
  rules below (approved 2026-10-25).
- Placing an order reserves stock for `CHECKOUT_RESERVATION_MINUTES`
  (30) for every stock-tracked variant. Staff confirmation consumes the
  reservation and deducts stock; an unreserved item whose variant became
  tracked after the order was placed is stock-checked and deducted at
  confirmation.
- An order whose reservation expires while it is still PENDING is
  **cancelled automatically** by the `expire-pending-orders` Celery Beat
  task (approved 2026-10-13): stock is released, status becomes
  `CANCELLED`, and the customer is emailed to place a new order. An expired
  order can never be confirmed.
- Every storefront order needs a phone (issue #630). Checkout validation
  (`/api/v1/checkout/validate/`) and order creation
  (`/api/v1/checkout/confirm/`) refuse a shipping address without a valid
  phone, with "Add a valid phone number to this shipping address before
  placing the order." The order's `shipping_address_snapshot.phone` stores
  the normalised phone. Staff-created orders need a customer phone instead
  (see [Sales](#sales)). The number is not verified by SMS yet.
- A storefront order stores a billing address (issue #637) in
  `Sale.billing_address_snapshot`. Checkout accepts an optional
  `billing_address_id`, which must be one of the customer's own active
  `BILLING` addresses. Without it the billing address is the shipping
  address, copied. Orders placed before this, and staff-created orders,
  keep `{}`: a storefront order with `{}` is shown as "same as shipping
  address", and a staff order as having no billing address. Public order
  tracking never exposes it.
- Customers may cancel only their own PENDING orders. Status changes lock
  the Sale row, so a cancellation cannot overwrite a confirmation.
- Discounts and taxes are not supported on storefront orders: confirmation
  is refused unless total = subtotal + shipping.
- The shipping zone of an order is resolved from the delivery address in
  this order of precedence (approved 2026-10-25): the zone the customer
  chose for the address (`CustomerAddress.shipping_zone`, when still
  active) → postcode rule → city rule → the default zone. Shipping charges
  are always the zone's `ShippingRate` for the chosen method, computed on
  the backend; the storefront never sends a charge.
- Confirmation debits Accounts Receivable and credits product and shipping
  revenue. COD collection (`collect_sale_payment` permission, DELIVERED
  orders only, once) debits the COD payment method's asset account and
  credits Accounts Receivable by the amount posted at confirmation; it is
  refused if that differs from the order total. The collection entry is
  linked as `Sale.collection_transaction`.

Order items carry `product_slug` and `product_image` (issue #933): the
product's default active image (else its first active image), the small
derived copy when it exists, as an absolute URL, or `null` without an image.
The customer order detail and the staff sale detail return both; the image
is read through a prefetch, so the query count does not grow with the number
of items.

### Emails

Order emails are queued after the order commits; a mail failure never
affects the order. An email stuck in PENDING for 15 minutes is
re-dispatched (at most 3 times) only if its template context was stored,
which is done for order emails but not for emails carrying tokens. An email
stuck in PROCESSING is marked FAILED and never resent automatically, since
it may already have been delivered.

The company name in the footer of transactional emails is the deployment
setting `EMAIL_FOOTER_COMPANY_NAME` (`EMAIL_FOOTER_COMPANY_NAME_SETTINGS`
in `env.py`, default `Best Technology BD` so existing deployments do not
change); it is passed to the templates as `footer_company_name`.

The order confirmation email carries the order's invoice PDF (an "Order
Summary" while the order is still pending; see
[Order invoice](#order-invoice)), issue #929. The file is built from the
order when the email is sent, never stored on the log, so a retry never
reuses stale bytes and the no-duplicate rules are unchanged. If the PDF
cannot be built the email is sent without it and the failure is logged.
Attachments are registered per email type in
`email_api/services/attachments.py`; internal order notification emails
carry none.

### Order notifications

Internal recipients (`OrderNotificationRecipient`, managed at
`/api/v1/email/order-notification-recipients/` behind the model's
view/add/change/delete permissions) are alerted when:

- any sale is created — POS (`create_sale`) or storefront checkout
  (`create_order`), every channel;
- an order is cancelled by the customer (`cancel_order`) or by staff
  (`update_sale_status` to `CANCELLED`).

Automatic cancellation of an expired reservation does **not** notify.
The alert is a short notice (invoice, channel, customer name, item count,
total, admin link) — not a copy of the order; it carries no line items,
address or phone. Each active, non-deleted recipient gets its own email,
idempotent per sale, event and recipient. Like customer order emails it is
queued after commit and never affects the order.

A recipient's email is stored lowercase by `save()` (API, admin, shell) and
is unique case-insensitively among non-deleted recipients (`Lower("email")`
constraint), so `Warehouse@example.com` and `warehouse@example.com` are one
recipient. Collecting active recipients also drops case-variant duplicates.

The currency shown in these emails and in the order confirmation email is
the deployment setting `STORE_CURRENCY` (`STORE_CURRENCY_SETTINGS` in
`env.py`, default `BDT`); it is also the fallback currency of competitor
price comparisons that have no snapshot yet.

---

## Accounting

Financial records are historical records.

Avoid modifying posted transactions.

Prefer adjustment entries.

---

## Customers

Customer balances must reflect:

- Sales
- Payments
- Adjustments

### Customer address creation

Creating an address (`POST /api/v1/customer-addresses/`) provisions a
`CustomerProfile` for the requesting user if none exists
(`customer_type="WEBSITE"`), inside the same transaction as the address.
Any authenticated user is eligible; role is not checked.

An existing inactive profile is never reactivated or replaced: creation
fails with `400`. A provisioned profile takes the new address's phone.
Listing addresses (`GET /api/v1/customer-addresses/`) never provisions a
profile — a user without one gets an empty list.

### Phone numbers

A phone is required (issue #630) on:

- every customer address, shipping and billing
  (`/api/v1/customer-addresses/`);
- signup (`POST /api/v1/auth/register/`);
- a customer created by staff (`POST /api/v1/customers/`);
- every order: the shipping address of a storefront order, the customer of
  a staff order.

One format, deliberately generic because the backend serves several
storefronts: `EcommerceBackend/core/phone.py` removes spaces, hyphens, dots
and parentheses, keeps an optional leading `+`, and requires 7-15 digits.
Serializers use `EcommerceBackend.core.serializers.fields.PhoneField`, which
stores that normalised form. A storefront may add a stricter local check of
its own.

A phone can never be cleared: an update that sends a phone must send a valid
one. A partial update that leaves the phone out is still accepted, so an
older phone-less address or profile can be edited and given a phone later.
Existing rows are not migrated, and the database columns stay optional. A
product-question guest is the one exception: they give an email **or** a
phone (see [Product questions](#product-questions)), so their account may
have no phone. Phones are not verified by SMS yet.

#### User phone

`User.phone` (issue #669) is the account's one canonical phone, meant to
replace `CustomerProfile.phone` and later serve as a login credential.

- **Optional and unique.** A user may have none; a number belongs to at most
  one user (database unique constraint). A blank value is stored as `NULL`,
  never `""`, so any number of users can have no phone. Existing users are
  not backfilled.
- **One stored form**, set by `USER_PHONE_PATTERN_SETTINGS` (default
  `^\+88\d{11}$`: `+88` and 11 digits, e.g. `+8801712345678`, 14
  characters) with the message `USER_PHONE_MESSAGE_SETTINGS`. Separators are
  removed first, so `+88 01712-345678` is accepted and stored as
  `+8801712345678`. A deployment in another country sets its own pattern;
  no code changes.
- **Model validation (issue #865).** The field carries a validator for the
  same pattern, so `full_clean()` and the Django admin form refuse a value
  outside the stored form (e.g. `call me`); the admin form does not strip
  separators, it expects the stored form. `save()` itself still does not
  validate and existing rows are not migrated.
- **Where.** Writable through staff user create/update
  (`/api/v1/users/`), the profile serializer and signup; returned by the
  user list, detail and profile responses. Signup requires it in this form
  (a number another user has is refused) and still also fills
  `CustomerProfile.phone` until that field is migrated.
- **Not yet:** login by phone, one-time codes, and keeping the two phone
  fields in sync when a customer edits their profile.
- **A customer's phone is read from `User.phone` first** (issue #675), else
  from `CustomerProfile.phone` until that field is migrated and removed
  (`CustomerProfile.account_phone`). **Issue #726 narrowed this:** the
  customer list and detail (`/api/v1/customers/`, `/api/v1/customers/{id}/`)
  now return `User.phone` only (`null` when the account has none), and the
  phone search, `duplicate_phone` and `phone_valid` read `User.phone` only,
  so `CustomerProfile.phone` is never shown or matched there. `User.phone`
  is unique, so `duplicate_phone=true` matches no customer. The fallback
  is still used by the staff-order "customer needs a phone" check. Writing
  `CustomerProfile.phone` through `/api/v1/customers/` is unchanged and does
  not update `User.phone`.
- **Customers with a phone (issue #716).**
  `GET /api/v1/customers/?has_phone=true|false` keeps the customers whose
  user account has (or has no) phone. It reads `User.phone` only, so a phone
  that exists only on `CustomerProfile.phone` counts as no phone; omitted
  means no filtering.
- **Valid or invalid phone (issue #723).**
  `GET /api/v1/customers/?phone_valid=true|false` checks the phone the list
  shows (`User.phone` only, never `CustomerProfile.phone`, since issue #726)
  with the shared rule
  (separators ignored, optional leading `+`, 7 to 15 digits): `true` keeps
  the valid ones, `false` the customers that have a phone which is not
  valid. A customer without a `User.phone` (including one whose phone exists
  only on `CustomerProfile.phone`) is in neither; use `has_phone` for them.
- **Repeat and reachable customers (issue #750).**
  `GET /api/v1/customers/?repeat_customer=true|false` and
  `?reachable=true|false` back the overview cards: `true` returns the
  active profiles the card counts (two or more qualifying orders; a valid
  `User.phone` or a valid email), `false` the rest, so a filtered count
  equals its card. Omitted means no filtering.
- **Customers with a shipping address (issue #743).**
  `GET /api/v1/customers/?has_shipping_address=true|false` keeps the
  customers with (or without) at least one saved shipping address. Only
  active, non-deleted `SHIPPING` addresses count; billing, inactive and
  deleted ones do not, and a customer is listed once however many
  addresses they have. Omitted means no filtering.
- **Customers who have ordered (issue #740).**
  `GET /api/v1/customers/?has_ordered=true|false` keeps the customers with
  (or without) at least one qualifying order: an active order on any
  channel in any status except `CANCELLED` and `RETURNED`, the same orders
  the customers overview counts as *ordering customers*, so the filtered
  count equals that card. A customer who only ever cancelled or returned
  is not a customer who has ordered. Only active profiles are listed for
  `true`, as in the overview. Omitted means no filtering.
- **Customers with an email (issue #719).**
  `GET /api/v1/customers/?has_email=true|false` keeps the customers whose
  user account has (or has no) email, the same way `has_phone` does for
  `User.phone`; omitted means no filtering.
- **Duplicate phones on the users list (issue #700).**
  `GET /api/v1/users/?duplicate_phone=true|false`, like `duplicate_email`
  and the customers list filters. `User.phone` is unique in the database, so
  it alone can never be duplicated: the filter uses the same effective phone
  as the customer list (`User.phone`, else `CustomerProfile.phone`), counted
  over every account (staff, owners and customers) even though the list
  shows only staff and owners. `true` is the accounts that share a phone;
  `false` is everything else, including accounts with no phone. Numbers are
  compared exactly as stored, so one number in two formats is not matched.
  The list still shows `User.phone` only.
- **Copying existing phones (issue #671).**
  `python manage.py migrate_profile_phone_to_user --dry-run` reports, and
  without `--dry-run` copies, each `CustomerProfile.phone` onto its user in
  the stored form (`01712345678` and `+88 01712-345678` both become
  `+8801712345678`). It only fills a user with no phone, never overwrites,
  never touches `CustomerProfile.phone`, and is safe to run again. Rows it
  cannot copy are skipped and listed by `--report file.csv`: a phone that
  does not convert (`invalid`), a user who already has another phone
  (`user_has_other_phone`), a number another user already has
  (`taken_by_other_user`) and a number several profiles claim
  (`claimed_by_several_profiles`, left for a person to decide). Resolve the
  skipped rows, run it again, and only then remove `CustomerProfile.phone`.
- **Filling a missing phone from a shipping address (issue #737).**
  `python manage.py migrate_shipping_phone_to_user --dry-run` reports, and
  without `--dry-run` fills, the `User.phone` of customers that have none
  from their shipping addresses. Only active `SHIPPING` addresses with a
  phone count (billing, inactive and deleted ones do not), newest first; the
  newest address whose phone converts to the stored form is used, so an
  older valid phone is used when the newest is unusable. It only fills an
  empty phone, never overwrites, is safe to run again, and changes neither
  the addresses nor `CustomerProfile.phone`. Rows it cannot fill are skipped
  and listed by `--report file.csv`: no active shipping address with a phone at
  all (`no_shipping_phone`: no address, billing or inactive only, blank
  phone; address columns empty), a phone that cannot be converted
  (`invalid`), a
  number another user already has (`taken_by_other_user`) and a number
  several customers would claim (`claimed_by_several_customers`). The report
  also gives `candidates`, the number of distinct usable phones across the
  customer's shipping addresses: above 1, the newest was a guess worth
  reviewing. Deleted accounts are skipped.

### Customer signup report

`GET /api/v1/customers/reports/new-customers/` returns a day-by-day
count of customer profiles whose account registered within a reporting period
ending today (`days`, default `90`, max `365`), zero-filled for dates
with no signups and grouped by the account's registration date
(`User.date_joined`, issue #795). Soft-deleted
(`is_active=False`) profiles are excluded. It requires
`customer_api.view_customerprofile` (issue #652), is not paginated, and does not honour the list endpoint's filters, search
or ordering, since `days` already defines the window — mirroring
`GET /api/v1/sales/reports/performance/`.

### Monthly signup report

`GET /api/v1/customers/reports/monthly-signups/` (`view_customerprofile`,
issue #991) returns new customers per calendar month for the admin
analytics bar chart: the last 12 months including the current, unfinished
month, oldest first, zero-filled, as `data.monthly_trend` (`month` as
`YYYY-MM`, `count`) with `data.period`. Counted by the account's
registration date (`User.date_joined`), soft-deleted profiles excluded, so
imported customers fall in the month their account was originally created.
No parameters, not paginated.

### Login

`POST /api/v1/auth/login/` takes `{credential, password}` (issue #698). The
credential is an email, a username or a phone number, looked up by
`user_api.credentials.find_user_by_credential`, the same lookup
`EmailOrUsernameBackend` uses:

- Order: email, then username, then phone, so a username that looks like a
  phone number still wins. Email and username ignore case; a soft-deleted
  account is never found.
- A phone is matched against `User.phone` (the stored form). Accepted:
  `+8801711000001`, `8801711000001` and the local `01711000001`, whose
  leading `0` is completed with `USER_PHONE_LOGIN_PREFIX_SETTINGS` (default
  `+88`, like the default phone pattern), spaces and dashes ignored. **An
  unverified phone can log in**; a password is always required, and a phone
  is not a credential on its own.
- An unknown credential and a wrong password both return
  `401 Invalid credential`, with the same response time (a dummy hash is
  spent for an unknown one), so login never reveals which accounts exist.
- A correct password on an inactive account returns
  `403 This account is deactivated.` and no tokens (only after the password
  is right, so a guesser learns nothing). Before #698 such an account got
  tokens that every later request rejected.
- An account with no usable password (a guest account) cannot log in.
- `last_login` is not updated. `POST /api/v1/auth/login/` is throttled to
  `10/min` per IP and `POST /api/v1/auth/register/` to `5/hour` per IP
  (issue #663), the same `AnonRateThrottle` pattern
  `PasswordResetRequestView` already used. Disabled only in
  `EcommerceBackend/test_settings.py` (`AUTH_THROTTLING_ENABLED = False`),
  since the Django test client's fixed IP would otherwise make existing
  tests that call these endpoints many times in a row trip the limit.

### Promotional SMS opt-out

First step of bulk SMS campaigns (issue #702). A customer can opt out of
**promotional** SMS; staff can set it too.

- Stored on `CustomerProfile`: `sms_marketing_opt_out` (default `false`),
  `sms_marketing_changed_at` and `sms_marketing_changed_by` (`CUSTOMER` or
  `STAFF`). A change records when and by whom; setting the value it already
  has changes nothing (`customer_api.services.set_sms_marketing_opt_out`).
- **It only affects promotional SMS (campaigns).** Transactional SMS (phone
  verification codes, the welcome SMS, order messages) are never blocked.
- The customer reads and changes it through
  `GET/PATCH /api/v1/customers/me/sms-preferences/` (signed-in, own profile
  only, no id needed; 404 without a profile). It is not part of the customer's
  own `PATCH /api/v1/customers/{id}/`.
- Staff set it with `PATCH /api/v1/customers/{id}/`
  (`change_customerprofile`); the customer detail returns the three fields
  and the list filters with `?sms_marketing_opt_out=true|false`.
- Campaigns (next issues) skip an opted-out customer, and a number is
  skipped when **any** account with that number has opted out. The
  preference is checked again when each message is sent.

### SMS templates

Step 2 of bulk SMS campaigns (issue #704): reusable message texts a campaign
can start from (`sms_api.SmsTemplate`).

- A template has a name and a body. The name is unique case-insensitively,
  spaces collapsed, and a deleted template keeps its name taken. Delete is a
  soft delete (`is_active`); there is no restore yet.
- Placeholders: `{first_name}`, `{full_name}` and `{store}` (the store
  address, `FRONTEND_BASE_URL`, as in the other SMS). A customer without a
  name gets `Customer`. Anything else in braces, an unbalanced `{`/`}` or a
  body over 1,000 characters is rejected when saving. Rendering is plain
  substitution, never `str.format`, and a name that itself contains
  `{store}` is not expanded.
- **SMS size** (`describe_sms`): characters, encoding and parts. GSM-7 holds
  160 characters in one SMS and 153 per part when split (`{ } [ ] \ ^ ~ |
  €` count twice); any other character, such as an em dash `—` or Bangla,
  makes the whole SMS Unicode: 70 and 67. So the example Victory Day greeting
  costs 4 parts with `—` and 2 with a plain `-`.
- API `/api/v1/sms-templates/`: standard model permissions
  (`sms_api.view/add/change/delete_smstemplate`); search by name or body.
  `POST /api/v1/sms-templates/preview/` renders any body for a sample name
  and returns the message and its size; it sends and saves nothing.
- Templates are for **promotional** campaigns. They do not change the
  transactional SMS (verification code, welcome), which keep their own text.

### SMS campaigns

Step 3 of bulk SMS campaigns (issue #706): one promotional message sent to
many customers, batch by batch (`sms_api.SmsCampaign`).

- **Message:** copied from a template (or typed) when the campaign is
  created, so a later template edit never changes it. Same placeholders and
  validation as [SMS templates](#sms-templates). A `DRAFT` or `SCHEDULED`
  campaign can be edited (see "Editing before it starts" below).
- **Sender (masked or non-masked, issue #753):** `sender_type` is `MASKED`
  (default) or `NON_MASKED`. A masked message goes out with the configured
  sender ID (`SONGBIRD_SMS_CALLER_ID_SETTINGS`, the operator-approved mask);
  a non-masked one sends `SONGBIRD_SMS_NON_MASKED_CALLER_ID_SETTINGS`, a
  phone number the gateway has not registered as a mask, so it delivers it
  from its own number (issue #755). The gateway refuses a message without a
  sender value (`-61 Invalid parameter`), so omitting it is not an option. Chosen when the campaign is created and
  editable until it starts (draft or scheduled). It is copied onto every `SmsLog` the campaign creates
  (`SmsLog.sender_type`), so a retry goes out the same way and the history
  shows how each SMS was sent; the campaign test send follows it too. The
  sender setting for a mode is required only when sending in that mode. Welcome, phone verification
  and the staff test send stay masked unless the test send passes
  `sender_type`. The mode is not a permission of its own: choosing it needs
  the campaign's add/change permission, sending needs `send_sms_campaign`.
  The gateway bills non-masked messages at its separate non-masking rate.
- **Editing before it starts (issue #757):** a `DRAFT` or `SCHEDULED`
  campaign can be edited (name, template, message, sender, audience,
  lists) because nothing has been snapshotted or sent yet; a scheduled
  campaign stays scheduled at its time. Its time can be changed, or it can
  be sent now, through the send action (`scheduled_at` or none). Once it is
  `SENDING`, `COMPLETED` or `CANCELLED` it is locked. The edit and the
  start both lock the campaign row and re-check the status, so an edit
  cannot overlap the dispatcher starting it (it skips a locked row until
  the next tick). Retrying the failed messages of a finished campaign is
  not supported.
- **Audience:** all customers, or customers chosen by hand
  (`audience_type`, `customers`). Eligible means an active customer with a
  valid phone (`User.phone`, else the profile phone) who has not opted out
  of promotional SMS. **One SMS per distinct number**: numbers are compared
  in one form (`01711...`, `8801711...` and `+8801711...` are the same), and
  the lowest customer id wins. A number is skipped when **any** account that
  has it opted out. Skips are counted by reason (`OPTED_OUT`, `NO_PHONE`,
  `INVALID_PHONE`, `DUPLICATE`, and `INACTIVE` for customers chosen by hand).
  There is no maximum number of recipients.
- **Snapshot:** the audience is fixed when the campaign **starts** (at the
  scheduled time for a scheduled one), as `SmsCampaignRecipient` rows,
  unique per (campaign, phone). No message exists yet.
- **Batch sending:** a Celery Beat dispatcher turns the next
  `SMS_CAMPAIGN_BATCH_SIZE` (default 100) pending recipients into `SmsLog`s
  (type `CAMPAIGN`), waits `SMS_CAMPAIGN_BATCH_INTERVAL` seconds (default 60)
  and repeats until none remain, then marks the campaign `COMPLETED`. All
  state is in the database (`next_batch_at`, recipient status), so a restart
  resumes where it stopped and a number is never sent twice. The opt-out and
  the customer's active state are **checked again for each batch**; an
  ineligible recipient is `SKIPPED`. The stale-SMS recovery job is
  unaffected because waiting recipients have no `SmsLog`.
- **Stalled campaigns (issue #777):** a campaign is *stalled* when the
  dispatcher is overdue: `SENDING` with `next_batch_at` more than
  `SMS_CAMPAIGN_STALL_AFTER` seconds in the past (default 300), or
  `SCHEDULED` that long past `scheduled_at`. It means Celery Beat or the
  worker is probably stopped (normal lateness is under about 90 seconds).
  The campaign list and detail return `stalled` and `overdue_seconds`
  (null when not stalled) and the campaigns summary returns `stalled` (a
  count). It only reports: nothing is sent, resumed or cancelled, and
  because progress is in the database, restarting Beat/the worker resumes
  the campaign without resending.
- **Send now or schedule:** `POST .../send/` sends now, or with
  `scheduled_at` (at least a minute ahead; a time without an offset is read
  in `SMS_CAMPAIGN_TIMEZONE`, default `Asia/Dhaka`). Sending twice is refused.
- **Cancel:** a `DRAFT`, `SCHEDULED` or `SENDING` campaign can be cancelled.
  Recipients not yet dispatched are cancelled, and a message created but not
  yet picked up by the send task is failed. A message already handed to the
  gateway cannot be recalled. A `COMPLETED` campaign (every batch created)
  can still be cancelled while some of its messages are `PENDING`: those are
  failed, so a one-batch campaign can be stopped before the send task picks
  the messages up; once none is `PENDING` it is refused. A cancelled
  campaign stays as a record; there is no delete and no restore.
- **Preview** (`GET .../preview/`, draft or scheduled): recipients, skipped
  by reason, total SMS parts, up to three rendered samples and warnings: a
  Unicode message costs more parts, and a send time outside 9:00-21:00
  (campaign timezone) is flagged. Warnings never block a send.
- **Test send** (`POST .../test-send/`): one real SMS of the text, filled in
  with the sender's own name, to one number.
- **Progress:** `pending`, `in_progress`, `sent`, `failed`, `skipped`,
  `cancelled` counts on every campaign; `GET /api/v1/sms-logs/?campaign=<id>`
  lists its messages.
- **Permissions:** standard model permissions (`view/add/change_smscampaign`)
  for create, read and edit; the separate `sms_api.send_sms_campaign` for
  send, schedule, cancel and test send.
- Needs Celery Beat **and** a worker (see [docs/deployment.md](deployment.md)).
- **Imported contact lists** are a further audience source, see
  [below](#imported-contact-lists-and-the-do-not-message-list).

### Imported contact lists and the do-not-message list

Step 4 of bulk SMS campaigns (issue #708): send a campaign to phone numbers
that are not (necessarily) customers.

- **Contact list** (`SmsContactList`): a named, reusable list of imported
  numbers (`SmsContact`: canonical phone, optional name, unique per list).
  The name is unique case-insensitively, deleted names stay taken. It records
  who imported it, when, a free-text `source` and `consent_confirmed`.
  **Consent per import (issue #868):** every contact also records the
  consent confirmation of the import that added it (`consent_source`,
  `consent_confirmed_by`, `consent_confirmed_at`), because numbers appended
  later may come from another source and another person than the list's
  own. `POST .../{id}/import/` takes an optional `source` (default: the
  list's source); the list keeps its original `source`. Contacts that
  existed before are filled from their list's record by the migration.
- **Import:** a CSV file (`file`, multipart, UTF-8 with or without a BOM, at
  most 5 MB), an Excel `.xlsx` workbook (same field and cap; recognised by
  its content, not its name; only the first sheet is read, at most 100,000
  rows and 10 columns; a number cell is read as a whole number, so a
  stripped leading 0 is handled by `add_leading_zero`; old `.xls` is
  refused; issue #714) or pasted `text` (JSON, subject to Django's request-size
  limit; there is no row limit). The header row is optional: with one, the
  phone column is `phone`/`mobile`/`number` and the name column `name`;
  without one, the first column is the phone and the second the name. `,`,
  `;` and tab separators are accepted.
- **Numbers** are normalised like everywhere else (`01711...`, `8801711...`
  and `+8801711...` are one number), then must match the deployment's stored
  phone pattern (`USER_PHONE_PATTERN_SETTINGS`), so a number whose leading 0
  was removed by a spreadsheet is reported as invalid (with its row number)
  instead of becoming a wrong international number. A number is kept once
  per file; the first occurrence (and its name) wins.
- **Missing leading 0 (opt-in, issue #712):** the import preview, create and
  append take `add_leading_zero` (default `false`). When set, a number that
  is invalid as written is retried once as `USER_PHONE_LOGIN_PREFIX_SETTINGS`
  + `0` + the digits (how login completes a local number) and accepted only
  if that matches `USER_PHONE_PATTERN_SETTINGS`. A number starting with `+`
  or `0` is never touched and nothing else is guessed. The report's
  `leading_zero_added` counts the numbers corrected, so the preview can show
  them. It assumes local numbers are written with a leading 0, as in
  Bangladesh; a deployment whose numbers take none gets no corrections.
- **Consent:** every import (create and append) needs
  `consent_confirmed: true`, confirming the people agreed to receive
  promotional SMS. This is a record, not legal advice: the business is
  responsible for having the consent.
- **Preview before saving:** `POST .../sms-contact-lists/import-preview/`
  (and `.../{id}/import-preview/` when appending) saves nothing and reports
  valid, duplicate and invalid numbers, numbers on the do-not-message list
  (never imported), numbers already in the list, and numbers that already
  belong to customers. The preview and the import use one parser.
- **Appending** adds only new numbers to an existing list; deleting removes
  the list and its contacts, and is refused while a draft, scheduled or
  sending campaign uses it. A sent campaign keeps its own copy of each
  number and name, so history survives.
- **Campaign audience:** `audience_type` gains `NONE` (imported lists only);
  `contact_lists` can be combined with `ALL` or `SELECTED` customers. One SMS
  per distinct number, customers first: a customer always wins over a
  contact with the same number (the other is counted `DUPLICATE`).
  `{first_name}` is the contact's first word and `{full_name}` the whole name;
  a missing name becomes "Customer".
- **Opt-out still applies:** an imported number is skipped (`OPTED_OUT`)
  when any customer with that number opted out of promotional SMS.
- **Do-not-message list** (`SmsDoNotMessage`, `/api/v1/sms-do-not-message/`):
  numbers that never get promotional SMS, customers and imported contacts
  alike (skip reason `DO_NOT_MESSAGE`). It is checked when a campaign starts
  and again before **every batch**, so a number added while a campaign runs
  is not messaged. It never affects transactional SMS. There is no public
  unsubscribe link or "reply STOP" yet: staff add a number when someone asks.
- **Permissions:** standard model permissions:
  `view/add/change/delete_smscontactlist`
  (create needs `add`, appending numbers `change`) and
  `view/add/delete_smsdonotmessage`. Sending a campaign still needs
  `send_sms_campaign`.

### Self-service account update

`PATCH`/`PUT /api/v1/users/me/` (issues #694, #696) lets a signed-in user
change their `first_name`, `middle_name`, `last_name` and `username`, and
**add** an `email` or a `phone` while the account has none
(`UserSelfUpdateSerializer`):

- An email or phone is **never changed once set**. A value sent while one is
  already set is ignored (not rejected, and not even validated), as is the
  same value again or a blank one, so a client sending the whole profile
  keeps working. Staff change them through `change_user_email` and
  `change_customerprofile`.
- Adding uses the same checks as elsewhere: a phone goes through
  `clean_user_phone` (the stored `+88` form, one account each); an email is
  lowercased, valid and unique ignoring case ("A user with this email
  already exists.").
- The fill is one conditional update (`WHERE <field> IS NULL OR = ''`) and
  the name fields are saved with `update_fields`, so a parallel request
  cannot overwrite a value that was just set. If another account takes the
  value in the meantime the request fails with 400 and nothing is applied.
- A new phone or email starts unverified (a verified record exists only for
  the current phone; an email has none). No verification email is sent
  automatically: the customer uses the existing resend button.
- Any other field (`role`, `groups`, ...) is ignored; the response is the
  full profile. Before #694 this endpoint used the full profile serializer,
  so any signed-in user could change their own email, phone and role and
  assign themselves any group, and so its permissions.

### Customer registration date

Issue #795. A customer's registration date ("Registration Date" on the
customers list, "Member since" on the detail page) is the account's
`User.date_joined`, returned as `date_joined` by `GET /api/v1/customers/` and
`/{id}/`. `created_at` is still returned and is the profile row's own creation
time; it differs from `date_joined` for customers made by `import_orders`,
whose account is backdated to the original order but whose profile row is
not. The list orders newest-registered first by default
(`user__date_joined`; `ordering=created_at` still works), and the overview's
"new in 7 / 30 days" and the signup report count by `date_joined` so every
number agrees with the list. Stored dates are not rewritten.

### Customer profile access

`/api/v1/customers/` (issue #652) uses Django model permissions for staff,
as the endpoints fixed in #626 do, while a customer keeps access to their
own profile only:

| Action | Allowed |
|---|---|
| list, `reports/new-customers/` | `view_customerprofile` |
| retrieve | `view_customerprofile`, or the customer's own profile |
| update / partial update | `change_customerprofile`, or the customer's own profile |
| create | `add_customerprofile` |
| destroy (soft delete) | `delete_customerprofile` |

What an update may change (issue #654):

- **`customer_type` is fixed after creation, for everyone.** It records how
  the customer was created: signup, address provisioning and guest product
  questions set `WEBSITE`, and staff choose it in `POST /api/v1/customers/`
  (model default `POS`). No update changes it. A rare mistake can still be
  corrected by a superuser in the Django admin.
- **Staff** (`change_customerprofile`) can change the name, phone, Facebook
  URL and the staff `notes`.
- **A customer editing their own profile** can change only their name and
  Facebook URL. Not the phone (issue #694): the storefront does not let a
  customer change their email or phone, staff do.

Fields the editor may not change are ignored (not rejected), so a client
sending the whole profile keeps working.

Superusers hold every permission. Before #652 any signed-in user, including
a storefront customer, could list every customer, while staff holding
`view_customerprofile` could not view a single customer. The summary, cart
and wishlist endpoints keep their own permissions (below).

### Customer summary

`GET /api/v1/customers/{id}/summary/` (issue #647) returns order figures
for one customer, for the admin customer details page. It is its own
endpoint: no other customer response carries these figures. It counts
the customer's active (not soft-deleted) orders on every channel:

| Field | Rule |
|---|---|
| `net_ltv` | Sum of `total_amount` of `DELIVERED` orders. Pending, in-progress, cancelled and returned orders do not count. |
| `average_order_value` | `net_ltv` ÷ number of `DELIVERED` orders; `null` when there are none. |
| `total_orders` | Every order, any status. `cancelled_orders`, `delivered_orders` and `returned_orders` are given alongside. |
| `return_rate` | `RETURNED` ÷ (`DELIVERED` + `RETURNED`) × 100, one decimal place; `null` when both are zero. Only an order that reached the customer can be returned. |
| `last_order` | The most recent order of any status (`sale_date`, then creation time) as `{id, invoice_number, sale_date, status}`; `null` when there is none. |

It requires both `customer_api.view_customerprofile` and
`sale_api.view_sale`, since it reveals order figures; the customer
cannot read their own summary. It runs a fixed number of queries
whatever the number of orders. Store credit is not part of it.

### Customer cart and wishlist (staff)

Two read-only endpoints for the admin customer details page (issue
#650). They are separate endpoints; the customer's own `/api/v1/cart/`
and `/api/v1/wishlist/` responses are unchanged.

- `GET /api/v1/customers/{id}/cart/` returns the customer's **current**
  (active) cart only: each active item with a slim product (`id`,
  `name`, `slug`, `current_selling_price`, `default_image`), its
  `quantity` and `line_total` (current price × quantity), plus
  `total_quantity` and `subtotal`. Checked-out and abandoned carts are
  not shown. Without an active cart, `id` and `updated_at` are `null`
  and `items` is empty: viewing never creates a cart (unlike the
  customer's own cart endpoint). Requires
  `customer_api.view_customerprofile` and `cart_api.view_cart`.
- `GET /api/v1/customers/{id}/wishlist/` returns the customer's active
  wishlist items, newest first, paginated, with the same slim product.
  Requires `customer_api.view_customerprofile` and
  `wishlist_api.view_wishlist`.
- `GET /api/v1/customers/{id}/addresses/` (issue #728) returns the
  customer's active saved addresses, shipping and billing, newest first,
  not paginated, read-only (type, contact, address lines, city, state,
  postcode, country, delivery area). Requires
  `customer_api.view_customerprofile` and
  `customer_api.view_customeraddress`. The customer's own
  `/api/v1/customer-addresses/` still returns only their own addresses.
- `GET /api/v1/customers/{id}/verification/` (issue #770) returns
  `{customer_id, email_verified, phone_verified}` from a single database
  query, so the admin customers page can show the flags without growing
  the list response. The phone is verified when a verified record exists
  for the account's *current* phone, so a changed phone is unverified
  again; the email works the same way (issue #779): it is verified when
  the account has an email and a verified record for that *current* email
  (`EmailVerification.email`, compared case-insensitively), so a staff
  email change makes the account unverified again. This is the one rule
  behind `email_verified` in the users API, the email verification status
  endpoint, this endpoint and the customers filter. Records from before
  #779 were given the account's email at that time by a data migration, so
  nobody's status changed when it was deployed. No email or phone gives
  `false`. Requires
  `customer_api.view_customerprofile`.
- The customers list takes `?phone_verified=true|false` and
  `?email_verified=true|false` (issue #772), with exactly these rules
  (one shared definition in `customer_verification.py`, run as `EXISTS`
  subqueries so the list stays fast). `false` means not verified, so it
  includes a customer with no phone or no email, as the endpoint does.
  The list response is unchanged.

The customer cannot read their own data through these endpoints.

---

## Competitor price watching

`price_watch_api` (issue #808) records how competitors price the same
products. Competitors and their product URLs are **data managed through
the admin** — this shared, multi-storefront codebase hardcodes no store.

- **Linking never fetches.** Creating or editing a
  `CompetitorProductLink` does not fetch anything: the link becomes due
  and the background task (`price_watch_api.tasks
  .refresh_competitor_prices_task`, a Celery Beat entry) fetches it
  "in free time" — an optional server-local window
  (`PRICE_WATCH_WINDOW_START_HOUR`/`_END_HOUR`, unset = any time). The
  admin's refresh action (`POST /api/v1/price-watch/product-links/
  {id}/refresh/`, behind `refresh_competitor_prices`) only **queues** a
  background fetch; no scrape ever runs inside an HTTP request.
- **Fetching is rate-limited on purpose** — too-frequent requests are
  how a competitor or its firewall blocks our IP. Per-domain spacing
  (`PRICE_WATCH_MIN_DELAY_SECONDS`), a per-run batch cap
  (`PRICE_WATCH_BATCH_LIMIT`), a per-day ceiling
  (`PRICE_WATCH_DAILY_LIMIT`), staleness-only fetching
  (`PRICE_WATCH_REFRESH_INTERVAL_SECONDS`), and a **circuit breaker**:
  consecutive failures (`BLOCKED`/`NETWORK_ERROR`) pause the domain,
  doubling the backoff up to a week
  (`PRICE_WATCH_BLOCK_BACKOFF_SECONDS`). The fetcher never retries
  harder when blocked. All knobs are in `env.py`.
- **Every attempt is history.** Each fetch stores a
  `CompetitorPriceSnapshot` (price, optional regular price, status,
  HTTP status, error) — failures included, so the history shows honest
  gaps. Snapshots are immutable: written by the fetcher only (the admin
  exposes them read-only, no add/delete).
- **A blocked or stale competitor never reads as a price.** The
  comparison endpoint (`GET /api/v1/price-watch/products/{id}/prices/`)
  returns our price next to every competitor's latest known price with
  backend-computed deltas (`delta`, `delta_percent`), the fetch
  `status`, `is_stale` and `is_paused` — clients display these values
  and never recalculate.
- **Admin-only.** Competitor prices are internal data; every endpoint
  is behind Django model permissions and must never surface on a
  storefront endpoint.
- Extraction reads only the publicly advertised price: Open Graph
  `product:price:amount` → JSON-LD `offers.price` → the competitor's
  configured `price_selector`. A competitor product published without a
  price ("To be announced") records `NO_PRICE`, not an error. Only
  price + status are stored — no page content.
- One active link per product and competitor (a partial unique
  constraint); a second URL for the same competitor needs the first
  link deactivated first.

---

## Content Security

Rules approved 2026-08-25 for the Content Security Scanner
(`content_security_api`). These are the security-sensitive values the
scanner depends on; do not change them without a matching decision entry.

### Detection is configurable, not hardcoded

Every detection rule is a database row. Seven rule models back the seven
detectors. A rule is evaluated only when it is enabled (`is_enabled`),
active and not soft deleted. `is_enabled` is the administrator's detection
toggle and is deliberately separate from the `is_active` / `deleted_at`
pair that records deletion.

Rules are global: a rule applies to every scanned field of every content
type. There is no content-type scoping column.

Administrators never supply a regular expression. Keyword rules match
`WORD` (word boundaries) or `SUBSTRING`; domain rules match `EXACT` or
`SUBDOMAIN`. Patterns are built by the application from the literal rule
value, so there is no catastrophic-backtracking surface.

### Severity weights and risk score

| Severity | Weight |
|---|---|
| `INFO` | 0 |
| `LOW` | 10 |
| `MEDIUM` | 25 |
| `HIGH` | 50 |
| `CRITICAL` | 80 |

`risk_score` is the sum of the weights of the **distinct** findings, capped
at 100. Findings are deduplicated by (detector, rule, matched value) before
scoring, so the same match repeated within one field counts once; the
repetition count is recorded in the finding's `metadata["occurrences"]`.

### Status thresholds

| Score | Status |
|---|---|
| 0 | `CLEAN` |
| 1 - 24 | `LOW_RISK` |
| 25 - 49 | `REVIEW` |
| 50 - 79 | `HIGH_RISK` |
| 80 - 100 | `CRITICAL` |

### Seeded rule severities

Severity is graded by execution capability. `CRITICAL` is reserved for rules
that mean arbitrary script execution: the `script` tag, the `javascript:`
scheme and the `data:text/html` scheme. Remote-content embedding
(`iframe`, `object`, `embed`), `form`, inline event handlers and every
redirect mechanism including meta refresh are `HIGH`. Hidden-content
patterns are `MEDIUM`.

The seed migration installs **no keyword rules and no domain rules**. The
repository defines no suspicious keyword or domain list, and none is
invented; those tables start empty and are populated by authorised users.

The `BASE64` obfuscation indicator ships **disabled**, because migrated
WordPress content commonly carries legitimate `data:` image URIs.

### A finding is not a verdict

A rule match means content warrants a look, not that it is malicious.
Review states:

```text
PENDING -> FALSE_POSITIVE            (terminal)
PENDING -> CONFIRMED -> RESOLVED     (terminal)
```

Any other transition is rejected with a `ValidationError`. Review never
changes `risk_score` or `status`: the score states what was detected, not
what was concluded.

A re-scan replaces a scan's findings but carries forward the review state of
any finding that reappears identically, matched on (detector, rule, matched
value), so triage survives a rule change.

### What one scan run covers

`POST /api/v1/content-security/scans/` takes a `scan_type` that selects the
coverage. It defaults to `OBJECT`, so a request that names only a
`content_type` and an `object_id` means what it always did.

| `scan_type` | Covers | Required | Rejected |
|---|---|---|---|
| `OBJECT` (default) | One object | `content_type`, `object_id` | - |
| `CONTENT_TYPE` | Every object of one content type | `content_type` | `object_id` |
| `ALL` | Every supported content type | - | `content_type`, `object_id`, `field_names` |

`field_names` stays optional for `OBJECT` and `CONTENT_TYPE` and narrows the
scan to a subset of that content type's scannable fields.

The list of supported content types belongs to the backend
(`services/content_sources.py`); an `ALL` request never sends it, so a
content type added there is covered without a client change. A field that
has no meaning for the requested `scan_type` is rejected with a
`ValidationError` rather than ignored.

An `OBJECT` run embeds its results in the response's `scans`. A
`CONTENT_TYPE` or `ALL` run is unbounded, so it answers with its counters
and an empty `scans`; its results are read back from the paginated scan
list. All three run inside the request; a catalogue large enough to outlast
a request timeout is still the `scan_content` management command's job.
Scan records, findings, statuses and re-scan behaviour are identical
whichever coverage produced them.

### The scanner never modifies content

The scanner detects and reports. It does not delete, rewrite, sanitise,
strip HTML, replace URLs, unpublish, or deactivate any product or category,
and it makes no network request for any URL it finds. Domain rules are
evaluated against locally configured rows only. Sanitisation and
remediation are a separate future feature.

### Scanner version

`content_security_api.constants.SCANNER_VERSION` (currently `1.0`) is stored
on every scan. Increment it deliberately when detection behaviour changes,
so stale results can be identified and re-scanned.

## API Request Logging

Owned by `request_log_api`. Full specification:
[api-request-logging-plan.md](api-request-logging-plan.md).

### Every request is one record

`RequestLogMiddleware` writes exactly one `RequestLog` per HTTP request.
Requests are never deduplicated: ten calls to the same endpoint produce ten
records. Successful requests, validation failures, authentication failures,
permission failures, 404s, 5xx responses and unhandled exceptions are all
logged.

`REQUEST_LOG_EXCLUDED_PATH_PREFIXES` (default `/static/`, `/media/`) is the
only exemption, and `REQUEST_LOG_ENABLED=False` switches logging off
entirely.

### Logging never affects the API

Request logging is a best-effort secondary operation. Capture, build and
persistence are each wrapped; a failure is written to the
`request_log_api` logger and swallowed. A logging failure never changes a
status code, a response body or a business outcome, and no business logic
reads a request log.

### Logs are immutable

Records are created by the middleware only. `POST`, `PUT`, `PATCH` and
`DELETE` on `/api/v1/request-logs/` answer 405, and the Django admin
disables add, change and delete. Retention and cleanup are a controlled
operational process, not an API action.

### Sensitive data is never stored

Sanitization is centralised in
`request_log_api/services/sanitizer.py` and applied automatically to request
payloads, response payloads, query parameters, multipart form fields,
captured headers, structured error details and tracebacks. It is recursive,
so a secret nested inside a list inside an object is still redacted, and a
redacted value is replaced with `***REDACTED***` rather than removed.

Individual endpoints are never responsible for declaring what is sensitive.

`Authorization`, `Cookie` and API key headers are not on the captured header
allow-list, so they are never read into a log record at all. Uploaded file
contents are never stored: a multipart request is recorded by field name,
filename, content type and size only.

### Request logs and audit logs are separate

API request logs answer "who called which API, with what request, and what
happened". They are not entity audit logs and do not record before/after
field values. The two systems stay separate and may later be correlated
through `request_id`.

### The forwarded address is not trusted by default

`REQUEST_LOG_TRUSTED_PROXY_COUNT` defaults to `0`: `X-Forwarded-For` is
recorded as reported but `REMOTE_ADDR` is the client address. A deployment
behind a load balancer or reverse proxy must set the count to the number of
proxies it actually runs, and the client address is then read that many
entries from the right of the chain.

### Outcome classification

The HTTP status code is the source of truth; `outcome` is derived from it
for filtering and aggregation:

| Condition | `outcome` |
|---|---|
| status < 400 | `SUCCESS` |
| 400 ≤ status < 500 | `CLIENT_ERROR` |
| status ≥ 500 | `SERVER_ERROR` |
| unhandled exception reached the middleware | `EXCEPTION` |

`EXCEPTION` is narrower than `SERVER_ERROR`: it means an exception type and
traceback were captured alongside the 500.

---

## Blog

### Publication lifecycle

- A blog post is **always created as `DRAFT`**, whatever the request body
  says. `status` and `published_at` are not writable through the create or
  update serializers.
- Going live is a domain operation, not a field write:
  `POST /api/v1/blog/posts/{id}/publish/` sets `status` to `PUBLISHED` and
  stamps `published_at`; `POST /api/v1/blog/posts/{id}/unpublish/` returns
  the post to `DRAFT` and clears `published_at`. Republishing stamps a new
  date.
- Publishing an already-published post, or unpublishing a draft, is
  rejected with a 400.
- Editing a post never changes its publication state — a published post
  stays published and keeps its original `published_at`.
- A database check constraint keeps the two fields consistent: `PUBLISHED`
  implies a `published_at`, `DRAFT` implies none.

### Public visibility

Blog reading is public. An anonymous caller — and any authenticated caller
without `blog_api.view_blogpost` — sees **published, non-deleted posts
only**, on both list and detail. The restriction is applied to the queryset
before filtering, so `?status=DRAFT` and every other filter search within
the published set and can never surface a draft or a soft-deleted post.

The tag and category lists' `no_blog_post` filter follows the same gate
(`blog_posts_counted_for`): for a caller with `view_blogpost` every active,
non-deleted post counts, drafts included, so an editor does not mistake a tag
used only by a draft for an unused one; for everyone else only published
posts count, so the lists never reveal what is attached to a draft.

### Content

- `content` holds HTML and is stored verbatim; the blog owns no markup
  format.
- The slug is generated from the title on creation and is immutable
  afterwards, matching `Product`, `Category` and `Brand` (SEO safety). A
  client-supplied slug is ignored.
- The featured image is optional.
- SEO metadata (`seo_title`, `seo_description`, `seo_focus_keyword`,
  `seo_noindex`, `seo_nofollow`) lives on the post; there is no separate
  SEO record.
- Categories reuse the shared `Category` tree; a post may have several
  categories and several tags.
- Tags are written on create/update but are not included in blog post
  read responses (list or detail) — a post's tags are served by
  `GET /api/v1/blog/posts/{id}/tags/` and the blog tag endpoints.
- Deleting a post or a tag is a soft delete.

### Managing a post's tags

- `POST /api/v1/blog/posts/{id}/tags/add/` takes `tag_ids` (a
  non-empty list) and attaches those tags to the post. Every id must
  name an existing, active tag or the whole call is rejected with
  400 and nothing is attached; a tag already on the post is skipped
  rather than erroring. Mirrors
  `POST /api/v1/blog/posts/{id}/categories/` for categories.
- `DELETE /api/v1/blog/posts/{id}/tags/{tag_id}/` detaches one tag
  from the post. The tag must currently be mapped to the post, or
  the call is rejected with 400. Mirrors
  `DELETE /api/v1/blog/posts/{id}/categories/{category_id}/` for
  categories.
- Both require `change_blogpost`, like a normal post update, and
  leave every other tag or category association on the post
  unchanged.

### View count

- Every successful read of the post detail
  (`GET /api/v1/blog/posts/{id}/` — by id or slug) increments the post's
  `view_count` by one, atomically, and the response carries the new value.
- The counter is read-only everywhere: not writable through create or
  update, not exposed for assignment in the admin, and not reset by
  publishing or unpublishing.
- It is a plain lifetime counter — no per-user, per-day or bot
  de-duplication. The intended future use is ranking popular posts,
  categories and tags.

### Most-viewed posts

- `GET /api/v1/blog/posts/most-viewed/` is public and lists published
  blog posts ranked by `view_count`, highest first (ties broken by
  newest id).
- The listing covers published, active, non-deleted posts only, and is
  the same for every caller.
- Each entry is minimal: `id`, `slug`, `name` (the post title) and
  `view_count`.
- It is paginated in the project's standard shape.

### Post summary

- `BlogPost.summary` is an optional short text (160 characters at most,
  blank by default, surrounding whitespace trimmed) shown on the blog list
  cards of a storefront. It is plain text, not HTML.
- It is writable through the post create and update endpoints under the
  existing blog permissions (no separate permission) and is returned by the
  list and detail responses. A value over 160 characters is a 400.
- The list response (not the detail) also carries a read-only
  `card_summary`, the text a card shows: the post's `summary`, or when it
  is empty the first 160 characters of the content with tags removed
  (each tag becomes a space), entities decoded and whitespace collapsed,
  cut at a word boundary with an ellipsis. It is computed per response and
  never stored; the list reads only the first 4,000 characters of each
  post's content to build it, and still does not return `content`.
  Existing posts are not backfilled.
- `summary` stays the raw editable value, so an editor sees an empty field
  for a post that has none. Storefronts show `card_summary` on the list
  card only, not on the post page.

### SEO variables

- Posts imported from WordPress keep Rank Math variables in `seo_title`
  and `seo_description`. The blog post detail response resolves them when
  serving; the stored text is never rewritten, so the list endpoint (which
  has no SEO fields) is unaffected.
- `%sitename%` is the company name from Company Settings (else the existing
  `INVOICE_COMPANY_NAME` fallback), `%sep%` is a dash, and `%currentyear%`
  is the current year in the project time zone. The two misspellings found
  in the imported data, `%surrentyear%` and `%curentyear%`, resolve like
  `%currentyear%`.
- Repeated spaces are collapsed and the result is trimmed. Any other
  `%variable%` is left exactly as written, and text without a variable is
  returned unchanged.
- Staff who open a post in an editor see the resolved text; saving a field
  stores what was submitted.

### Blog categories

- `GET /api/v1/blog/posts/categories/` is public and lists the
  categories that carry at least one published blog post, each with its
  `blog_post_count`, busiest category first (ties broken by name).
- The count covers published, active, non-deleted posts only, and is the
  same for every caller. Categories without any such post are omitted.
- A post counts only on its own categories; a parent category does not
  roll up its children's posts.
- Each entry is minimal: `id`, `name`, `blog_post_count`.

### Blog tags

- A tag name is unique, case-insensitively, across tags.
- A tag name is trimmed, inner whitespace collapsed and title-cased on
  the way in ("  seo   tips " becomes "Seo Tips"), so the uniqueness
  check runs against the stored form.
- A tag name may contain only letters, digits, spaces, parentheses,
  ampersands, dots, plus signs and hyphens. Decorative characters
  ("#", "@", "!", "_") and non-ASCII letters are rejected, and a name
  must contain at least one letter or digit ("..." is rejected).
- The slug is generated from the name on creation and immutable
  afterwards; renaming a tag does not move its slug. A slug given
  directly to the update endpoint is honoured if it is well-formed
  (lowercase letters, digits and single hyphens, neither leading nor
  trailing) and not already taken; anything else is rejected.
- `legacy_id` is migration-owned and is not accepted by the API or the
  Django admin; it is read-only everywhere.
- The Django admin enforces these same name rules: names are
  normalised on the way in and a duplicate name (case-insensitively,
  the tag's own name excepted) is rejected. The slug is read-only
  there, so it keeps the value generated at creation.
- Deleting a tag from the Django admin (single or bulk) goes through
  the same rule as the API: it soft-deletes, and a tag assigned to
  any blog post is refused rather than deleted.
- `?inappropriate=true` on `GET /api/v1/blog/tags/` lists tags whose
  *stored* name fails today's character rule (a disallowed character,
  or no letter or digit) - typically data migrated before the rule
  existed, since `import_blog_tags` writes legacy names directly and
  bypasses it. `?inappropriate=false` lists tags whose name still
  passes. The name is judged exactly as stored, not re-trimmed or
  re-collapsed first.
- `POST /api/v1/blog/tags/{id}/fix-name/` rewrites one tag's name to
  satisfy the character rule by stripping every disallowed character
  outright - including non-ASCII letters, with no transliteration
  (`"café"` becomes `"Caf"`, not `"Cafe"`) - then normalizing what's
  left the same way create/update do. A tag whose name already
  passes is returned unchanged. It fails with 400, leaving the tag
  untouched, when nothing usable remains (no letter or digit
  survives) or the fixed name collides, case-insensitively, with
  another tag's name; neither case is resolved automatically
  (no placeholder name, no merge). The slug is never touched.
- `POST /api/v1/blog/tags/fix-names/` applies the same fix to every
  currently inappropriate tag in one pass and returns a summary:
  `fixed` (`id`, `old_name`, `new_name`) and `skipped` (`id`, `name`,
  `reason`) for a tag that could not be fixed. One tag's failure
  never rolls back tags already fixed earlier in the same run.
  `?ids=` and/or `?slugs=` (each comma-separated, repeatable)
  restrict the run to the tags they name instead of every tag; an id
  or slug matching no non-deleted tag is reported under `not_found`
  (`identifier`, `type`), and a tag matched by both an id and a slug
  is only fixed once. Both fix endpoints require `change_blogtag`,
  like a normal tag update.
- `GET /api/v1/blog/tags/counts/` is public and lists the tags that
  carry at least one published blog post, each with its
  `blog_post_count`, busiest tag first (ties broken by name).
- The count covers published, active, non-deleted posts only, and is the
  same for every caller. Tags without any such post are omitted. A post
  on several tags counts on each of them.
- Each entry is minimal: `id`, `name`, `blog_post_count`.
- `GET /api/v1/blog/posts/{id}/tags/` is public and lists the tags
  attached to one blog post (identified by id or slug). It applies the
  same public visibility gate as the post detail read: a caller without
  `view_blogpost` reaches published posts only. Inactive and
  soft-deleted tags are omitted. Each entry is minimal: `id`, `name`,
  `slug`, ordered by name. The response is a plain, unpaginated list.

`GET /api/v1/seo/sitemap-urls/` (`meta_api`) is public, read-only and
unpaginated. It returns `products`, `categories`, `brands` and `blogs`,
each always present as a list of `{slug, lastmod}`:

- **Products** — active and not soft-deleted; `lastmod` is `updated_at`.
- **Categories** — active, not soft-deleted, non-empty slug; `lastmod` is
  `updated_at`.
- **Brands** — active, not soft-deleted, non-empty slug; `lastmod` is
  `updated_at`.
- **Blog posts** — active, published, not soft-deleted, `seo_noindex`
  false, non-empty slug; `lastmod` is `published_at`.

"Not soft-deleted" means `deleted_at` is null. Timestamps are ISO 8601 in
UTC. The storefront builds the URLs from the slugs.

## CMS (Phase 1 — global sections)

`cms_api.CmsSection` is a Wagtail snippet holding one content block whose
type matches its immutable `section_type`. Architecture:
[cms-architecture.md](cms-architecture.md).

- **Create never implies publish.** A new section is a draft
  (`live=False`); `status` is not writable through CRUD. Publishing is
  `POST /api/v1/cms/sections/{id}/publish/` behind
  `publish_cms_section`.
- **`section_type` is immutable** after creation. `content` must hold
  exactly one block of that type; unknown types and multi-block content
  are rejected with 400.
- **Optimistic locking.** A write carrying `base_revision_id` that is not
  the section's latest revision is rejected with 409
  (`revision_conflict`).
- **Unpublish** (`unpublish_cms_section`) hides the section without
  deleting it; unpublishing a draft is a 400.
- **Archive** (`archive_cms_section`) sets `archived_at` and excludes the
  section from the default listing (`?archived=true` lists archived
  ones). There is no unarchive in Phase 1. Archiving twice is a 400.
- **Delete is soft** (`delete_cmssection`) and dependency-guarded: while
  any other object references the section (Wagtail `ReferenceIndex`),
  deletion is refused with 400. The references are listed at
  `.../{id}/references/`.
- **Rollback** restores an older revision's content as a *new* revision
  and publishes it (audit trail stays intact). It is gated by
  `publish_cms_section`, matching its publish effect.
- **Section-type schemas** are read from
  `GET /api/v1/cms/section-types/` (authenticated, no model permission);
  the type registry is code-owned, not admin-defined.
- **`features` item fields `badge` and `url`** (issue #909) are both
  optional, defaulting to `""`; existing `features` content saved before
  they existed keeps validating unchanged. `url` is unused by every
  feature tile today — nothing requires one.
- **`announcement_marquee`** (issue #909) holds a single `messages`
  field: an ordered, non-empty list of plain strings. There is no
  per-message styling or link; it is a plain scrolling text bar.

## CMS (Phase 2 — pages)

`cms_api.CmsPage` is a Wagtail page composed of ordered
`CmsPageSection` rows. Architecture:
[cms-architecture.md](cms-architecture.md).

- **Create never implies publish.** A new page is a draft
  (`live=False`). Publishing is `POST /api/v1/cms/pages/{id}/publish/`
  behind `publish_cms_page`; unpublish and archive/restore have their
  own permissions. Rollback restores an old revision and publishes it
  as a new one, gated by `publish_cms_page`.
- **Templates seed, never constrain.** `template_key` is code-owned
  (`cms_api/pages/templates.py`) and only seeds the initial
  composition; sending both `template_key` and `sections` is a 400.
- **Reserved paths.** A slug that would land on a `CMS_RESERVED_PATHS`
  storefront route is rejected with 400 on create and update.
- **Composition XOR.** Each row is either a link to a global
  `CmsSection` or exactly one local content block — never both, never
  neither. Removing a row never deletes the referenced section, and
  every composition write snapshots a page revision.
- **Optimistic locking.** A write carrying `base_revision_id` that is
  not the page's latest revision is rejected with 409
  (`revision_conflict`).
- **Dependency-guarded delete** (`delete_cmspage`): a page with child
  pages is refused with 400 listing them; deleting the subtree requires
  `?acknowledge=true`.
- **Management reads need a permission.** `GET /api/v1/cms/pages/` and
  `/{id or slug}/` return drafts and current composition, so they
  require authentication and `cms_api.view_cmspage` (issue #849); an
  anonymous caller gets 401, a user without it 403. The only anonymous
  page read is `/api/v1/cms/public/pages/`.
- **Public reads are draft-isolated.**
  `GET /api/v1/cms/public/pages/?path=` serves published pages only:
  content comes from the published revision, and rows referencing
  unpublished or archived global sections are omitted.
- **Public reads can resolve by slug too.** `?slug=about-us` (issue
  #907) looks a page up by its own slug instead of its full tree path,
  matched the same way against the cached list (published/live pages
  only, 404 on no match); `path` wins if both are given. For a caller
  with only a single URL segment to resolve, not the full path, which
  includes the migrated site-root page's own slug segment (e.g.
  `/home-2/about-us/`). Assumes every live page's slug is unique,
  true today since every page is a flat, single-level child of the one
  site-root page.

## CMS (Phase 3 — scheduling, redirects, preview, sitemap)

Architecture: [cms-architecture.md](cms-architecture.md), §12 (scheduling),
§9 (redirects/sitemap), §5.7/AD-15 (preview).

- **Scheduling is publish-only.** `go_live_at`/`expire_at` are accepted
  only on `POST .../publish/` (pages and sections), never on
  create/update — `expire_at` is read straight off the live row by the
  sweep, so exposing it on an update endpoint would let a
  `change_cmspage`/`change_cmssection` holder silently schedule an
  unpublish without the `unpublish_cms_page`/`unpublish_cms_section`
  permission. Setting either writes the field and snapshots a new
  revision before publishing it; they cannot be combined with
  `revision_id`. `expire_at` must be in the future and after
  `go_live_at` when both are given.
- **The sweep** is the `cms-publish-scheduled` Celery Beat task (every
  5 minutes; see [deployment.md](deployment.md)), which runs Wagtail's
  own `publish_scheduled` command: it publishes due `go_live_at`
  revisions and unpublishes live content whose `expire_at` has passed,
  for both `CmsPage` and `CmsSection`.
- **A stale past `expire_at` is cleared on republish.** A revision
  whose embedded `expire_at` has since fallen into the past (e.g. the
  object already auto-expired once) is re-snapshotted with `expire_at`
  cleared before it is republished, so the very next sweep does not
  expire it again immediately.
- **Slug-change redirects** are created only at publish time —
  `publish_page`, `rollback_page` and the scheduled sweep all create
  one when a page's published path changes, and the same is done for
  every live descendant whose published path moves with it. A redirect
  always targets the page itself, resolved at lookup time, so every
  historical path collapses directly to the page's *current* canonical
  URL with no transitive chains; renaming back to an earlier slug
  drops the now-stale redirect instead of creating a loop. Wagtail's
  own `WAGTAILREDIRECTS_AUTO_CREATE` signal handler, which would
  otherwise create a redirect on every draft-only slug edit, is
  disabled in settings for exactly this reason.
  `GET /api/v1/cms/redirects/resolve/?path=` (public) resolves an old
  path to the current one, 404 if there is none or the target page is
  no longer live/archived. `GET /api/v1/cms/redirects/` (history) is
  gated on `view_cmspage` — `Redirect` belongs to
  `wagtail.contrib.redirects`, not `cms_api`, so it has no custom
  codename of its own, and redirects only ever exist as a byproduct of
  a CMS page's slug changing. An existing redirect is not a tracked
  `ReferenceIndex` reference, so it never blocks a page's
  dependency-guarded delete.
- **Preview tokens** (pages and sections): `POST
  .../{id}/preview-token/` (gated by `change_cmspage`/
  `change_cmssection`) issues a signed, 30-minute token scoped to one
  object and one specific revision, bound to the issuing user.
  `GET /api/v1/cms/public/preview/{token}/` (public — the token itself
  carries the binding) resolves it, re-checking the signature, the
  revision and that the same user still holds the edit permission, and
  returns the *previewed revision's* content — draft or not — with
  `Cache-Control: no-store`. Nested global sections inside a
  previewed page still resolve to their own published content; preview
  is scoped to the one previewed object, not to drafts of anything it
  references.
- **Sitemap** (`GET /api/v1/cms/public/sitemap/`, public) lists live,
  non-archived pages whose *published* `seo_noindex` is false. The
  published value, not the row's, is used for exactly the same reason
  public reads use the published revision for composition: a draft
  edit writes the field straight to the row before any publish.

## CMS (Phase 4A — navigation)

`cms_api.CmsNavigationMenu`/`CmsNavigationItem` are plain Django
models (no Wagtail revisions). Architecture:
[cms-architecture.md](cms-architecture.md).

- **One permission for everything.** `manage_cms_navigation` gates
  every menu and item operation — create, read, update, delete,
  reorder — not the usual add/view/change/delete split. The model's
  own auto-generated codenames (`add_cmsnavigationmenu`, etc.) grant
  nothing on their own.
- **`is_active` is the soft-delete flag, not a separate toggle.**
  `DELETE /api/v1/cms/navigation/{id}/` soft-deletes a menu
  (`is_active=False`), which also removes it from every read —
  management or public. The write serializers never expose
  `is_active` directly (a `PATCH` setting it is accepted but has no
  effect), so there is exactly one path that deactivates a menu.
  There is no restore action.
- **Items are an ordered, nestable tree per menu.** `label`,
  `link_type` (`PAGE`/`EXTERNAL`), and exactly one of `page`/
  `external_url` matching it (database `CheckConstraint`, re-checked
  in `clean()` and the write serializers). `parent` must belong to
  the same menu and cannot create a cycle (a descendant cannot become
  an ancestor of itself). `external_url` only accepts `http`/`https`.
  Switching `link_type` on an update requires explicitly providing the
  new target *and* clearing the old one in the same request — a
  partial update never silently clears a field it no longer needs.
  Deleting a parent item cascades to its children.
- **Public reads are draft-isolated and prune by subtree.**
  `GET /api/v1/cms/public/navigation/{key}/` 404s for an unknown or
  inactive menu key. An invisible item (`is_visible=False`) prunes
  its *entire* subtree (not just itself), and a `PAGE` item whose
  target is not live or is archived is omitted — the same rule every
  other public CMS endpoint enforces. Not cached (Phase 5).
- **`delete_page` is guarded against navigation references.** A
  `CmsPage` referenced by a `CmsNavigationItem` can never be deleted
  (the FK is `PROTECT`): unlike child pages and `ReferenceIndex`
  references, this dependency is **not** acknowledgeable —
  `?acknowledge=true` still returns 400 while any navigation item
  points at the page. The item must be removed or repointed first.

## CMS (Phase 4B — media)

`cms_api.CmsMediaConfig` is a singleton controlling upload limits for
Wagtail's own `Image`/`Document` models (no custom model). Architecture:
[cms-architecture.md](cms-architecture.md).

- **Exactly one `CmsMediaConfig` row can ever exist.** `save()` always
  writes to a fixed primary key, and a database `CheckConstraint`
  rejects any other row even if something bypasses `save()`.
  `get_solo()` is the only way code should read it — it creates the
  row with its defaults on first access.
- **One permission for everything.** `manage_cms_media` gates the
  config endpoint and both media resources alike.
- **Wagtail's own upload limits do not apply here.** They live only in
  Wagtail's admin *form fields*, never in `Image`/`Document.
  full_clean()` or a DRF serializer. Every limit is read from
  `CmsMediaConfig.get_solo()` instead, never from `WAGTAILIMAGES_*`/
  `WAGTAILDOCS_*` settings (none of which this project sets).
- **Upload validation never trusts the browser.** Images: size →
  allowed-extension check → a real Pillow decode (not just the
  filename) → the decoded format must match the claimed extension →
  pixel-count limit. Documents: size → allowed-extension check (no
  decode attempted). The `content_type` the browser sends is never
  the basis for a decision.
- **`alt_text` is `Image.description`, renamed, not a new field.**
  `title` is Wagtail's native field on both `Image` and `Document`,
  defaulting to the uploaded filename when omitted. `Document` has no
  description/alt-text equivalent.
- **Media is two resources.** `GET/POST/PATCH/DELETE
  /api/v1/cms/media/images/` and `.../media/documents/` — not one
  combined endpoint. There is no public read for either; media
  management is authenticated-only.
- **Delete is reference-guarded, never acknowledgeable.** A referenced
  image or document (via Wagtail's `ReferenceIndex`, the same
  mechanism `delete_section` uses) cannot be deleted; there is no
  `acknowledge` override, unlike the page delete guard.

## CMS (Phase 4C — audit log)

`GET /api/v1/cms/audit-logs/` is read-only, backed entirely by
Wagtail's own `PageLogEntry`/`ModelLogEntry` tables — no new storage.
Architecture: [cms-architecture.md](cms-architecture.md).

- **Gated on `view_cmspage`.** Same reuse already in place for
  `GET /api/v1/cms/redirects/`: audit history is a cross-cutting read,
  not a write on any one model, so it does not get its own codename.
- **Restricted to CMS-owned content types.** Only `CmsPage`,
  `CmsSection`, `CmsNavigationMenu`, `CmsNavigationItem`, `Image`,
  `Document` and `CmsMediaConfig` are included. `Product`, `Category`
  and `Brand` are registered as Wagtail snippets for chooser-block
  support and would log to the same `ModelLogEntry` table if ever
  edited through Wagtail Admin; that activity is explicitly excluded
  rather than left to leak in.
- **Two incompatible sources, merged in application code.** Page
  activity lives in `PageLogEntry`; everything else in `ModelLogEntry`.
  They cannot be combined in a single query (`PageLogEntry.object_id`
  is a Python property, not a database column), so each is filtered
  independently — by the date window and any `action`/`content_type`
  filter — before being merged and sorted by timestamp.
- **Query bounds are mandatory, not optional.** Defaults to the most
  recent 90 days; an explicit range wider than 365 days is silently
  clamped rather than rejected, so the "never load the full history"
  property holds regardless of what a caller asks for. `start_date`
  after `end_date` is a 400.
- **Every CMS write now produces exactly one correctly-attributed log
  entry.** This phase also closed three pre-existing gaps found by its
  own audit: page `archive`/`restore` previously logged nothing (now
  `cms_api.archive`/`cms_api.restore`); page deletion attributed the
  actor as "system" instead of the real user (`page.delete()` was
  missing `user=user`); page and section rollback were logged as a
  plain publish, indistinguishable from an ordinary one (now
  `cms_api.rollback`, a distinct action). Navigation (menu/item
  create/update/delete, and one entry per reorder call, not one per
  item moved) and media (image/document create/update/delete,
  `CmsMediaConfig` updates) previously logged nothing at all and now
  do, using Wagtail's core `wagtail.create`/`wagtail.edit`/
  `wagtail.delete` actions.

## CMS (Phase 5C — caching)

Public CMS reads are cached on the `"cms"` Redis alias with event-
driven invalidation, not a fixed TTL alone. Architecture, including
the exact signals and the generation-keyed cache keys:
[cms-architecture.md](cms-architecture.md#phase-5c-cache-consistency-hardening-2026-11-12).

- **Cached endpoints:** `GET /api/v1/cms/public/pages/` (list and
  `?path=` detail), `GET /api/v1/cms/public/sitemap/`,
  `GET /api/v1/cms/public/navigation/{key}/`, and
  `GET /api/v1/cms/section-types/` (one entry shared by every
  authenticated user — its content is derived entirely from code, not
  the database or the caller's identity).
- **Never cached:** `GET /api/v1/cms/public/preview/{token}/` (still
  sends `Cache-Control: no-store`, unchanged), an unknown/inactive
  navigation key, and an unresolved `?path=` lookup — a cache only
  ever holds a successful response.
- **Zero consistency window after a committed write.** Every cached
  payload lives under a generation-keyed key: a write advances the
  generation after its database commit, so pre-publish cache entries
  — including one an in-flight request started writing before the
  commit — are unreachable to every subsequent request. A global
  section change advances the generation of every cached page
  detail; the earlier `ReferenceIndex` fan-out is gone (the index
  reflects a page's *current*, possibly draft, composition rather
  than its *published* revision and could miss a page). The
  safety-net TTL (`CMS_PUBLIC_CACHE_TTL`, 5 minutes) now bounds only
  invalidation events the code has no hook for.
- **Every page publish, unpublish, archive, restore, delete and
  Wagtail Admin tree move invalidates every active navigation menu**,
  not only menus that reference that page — a menu embeds any PAGE
  item's resolved live state and published path.

## Sales campaigns

> Specified in issue #957, implemented in issue #959. Roadmap for what comes
> after: [promotions-plan.md](promotions-plan.md).

A **sales campaign** is a named, scheduled promotion that applies one
discount rule to many products at once, with optional banners and a landing
page. It lives in the new `campaign_api` app and sits on top of
[product discount prices](#product-discount-prices); it does not replace
them. It is unrelated to SMS and email campaigns.

### Lifecycle

A campaign has a stored state (`DRAFT`, `PUBLISHED`, `CANCELLED`) and a
**phase** worked out from the clock on every request, so no background job
is needed and a campaign starts and ends exactly on time:

| Phase returned by the API | When |
|---|---|
| `DRAFT` | not yet published |
| `SCHEDULED` | published and `now < start_at` |
| `LIVE` | published and `start_at <= now < end_at` |
| `ENDED` | published and `now >= end_at` |
| `CANCELLED` | cancelled by staff ("end now"), at any point after publishing |

- A campaign needs a start and an end to be published; both are stored in
  UTC and the admin form sends the browser's local time with its offset.
  Publishing with `start_now` sets the start to the moment of publishing.
  There are no open-ended campaigns.
- Creating a campaign always creates a draft; publishing and cancelling are
  separate actions behind their own permissions.
- A **draft** is fully editable. A **scheduled** campaign can be edited
  (dates are re-checked, see exclusivity; changing the selection rebuilds the
  stored product list in the same transaction). A **live** campaign can
  change its name, description, note, banners, CMS page and end time, and can
  have its product list refreshed; its rule, start and selection are locked
  so prices do not change under customers mid-campaign. Moving a live
  campaign's end later runs the same overlap check as rescheduling.
  Campaigns are edited with `PATCH` only (no `PUT`). **Ended** and **cancelled** campaigns are
  read-only; they can be cloned. The one exception is unlinking: a `PATCH`
  that only removes banners (a subset of the linked ones) and/or sets
  `cms_page` to `null` is accepted, so a page the campaign points at can be
  deleted. Linking something new or changing any other field is refused
  (issue #965). A deleted banner is not listed as linked in the campaign
  detail (issue #967).
- **Clone** creates a new draft with the same rule, selection and links and
  no dates. To reuse a campaign, clone it or give a draft new dates.
- **Delete** is a soft delete and is allowed only for a draft. A campaign
  that has been published can only be cancelled or left to end, so order
  history never points at a vanished campaign.
- Nothing is deleted when a campaign ends or is cancelled. Prices, banners
  and the landing page simply stop applying (below).

### The rule

One rule per campaign: `discount_type` (`FLAT` or `PERCENTAGE`) and
`discount_value`, the same limits as a product discount (a percentage is
above 0 and below 100; a flat amount is above 0). Each product in the
campaign may carry its own **override** (type and value) that replaces the
campaign rule for that product only. An override belongs to a hand-picked
product (it is stored on that selection, so it exists on a draft, survives
a refresh and is copied by a clone); it is copied onto the stored product
row at publish and refresh. The campaign-level rule is never copied: it is
read from the campaign, so editing a scheduled campaign applies at once.
Rounding is the product discount's: 2 decimals, half up.

### Choosing products

A campaign's products are chosen by any mix of:

- individual products,
- whole categories (with their sub-categories),
- brands,
- plus a list of products to **exclude**.

There is no limit on how many products a campaign covers. The selection is
turned into a stored product list (`CampaignProduct`) when the campaign is
published, and again whenever staff use **Refresh products** (allowed while
scheduled or live). Products added to a category later do not join until
the list is refreshed; refresh adds new matches and removes products that no
longer match, but never removes a hand-picked product.

**Preview** (`dry_run`, no write) reports, for a draft, how many products
match, how many will be discounted, and the products that will be skipped
with a reason:

| Reason | Meaning |
|---|---|
| `UPCOMING` | an upcoming product is never discounted |
| `OUT_OF_STOCK` | a product flagged out of stock is never discounted |
| `AMOUNT_NOT_BELOW_PRICE` | the rule would not bring the price above 0 and below the regular price |
| `IN_OTHER_CAMPAIGN` | already in a published campaign whose dates overlap (the other campaign's name is returned) |

Upcoming, out-of-stock and amount-not-below-price products stay in the
stored list but are not discounted while the condition holds: a product that
goes out of stock mid-campaign is simply sold at its non-campaign price
until the flag is cleared. A product in another campaign (`IN_OTHER_CAMPAIGN`)
is left out of the stored list.

### One campaign per product at a time

A product can be in **only one published campaign at any moment**.
Campaigns whose date ranges do not overlap can share a product (December
and January sales). Exclusivity rules:

- A draft reserves nothing; products are reserved when the campaign is
  published, and released when it ends or is cancelled.
- At publish, products already in an overlapping published campaign are left
  out and reported in the preview and the response; the publish still
  succeeds. After fixing the dates or the other campaign, **Refresh
  products** brings them in.
- Changing the dates of a scheduled campaign, or moving a live campaign's
  end later, is refused (400, with the clashing products under
  `errors.conflicts`) if the new range would overlap another campaign on any
  of its stored products.
- Publishing needs at least one product that can be discounted (400
  otherwise, nothing stored), a future end, and both dates (or `start_now`).
- The rule is enforced in the service inside a transaction with the product
  rows locked, so two simultaneous publishes cannot both claim a product.
  There is no database range constraint: the test database is SQLite and
  Django's exclusion constraint is PostgreSQL-only.

Because of this, a product has at most one campaign at any instant, and the
price rule needs no tie-break between campaigns.

### Price priority

The effective price (`product_api/services/pricing.py`) gets one more step:

1. **Live campaign price**, when the product is in a `LIVE` campaign and it
   applies: the product is not upcoming and not out of stock, and the
   campaign price (rule or override, rounded) is above 0 and below the
   regular price.
2. Otherwise the product's **own discount** (unchanged rules).
3. Otherwise the **regular price**.

The campaign wins even when the product's own discount would be cheaper.
When the campaign ends or is cancelled, the stored own discount applies again
(if it is still valid), then the regular price. Nothing is written to the
product when a campaign starts or ends, so there is nothing to revert: the
price simply changes with the clock. Price history never records campaign
prices.

The campaign price is used everywhere the effective price is used: product
list and detail, cart, checkout validation and order creation, the free
shipping threshold subtotal, price range, price sorting and the `on_sale`
filter, System Builder lists, the customer activity report and price watch.
One function, `product_api.services.pricing.resolve_price`, decides the price,
its source (`CAMPAIGN`, `PRODUCT_DISCOUNT`, `REGULAR`), the campaign and the
end moment; the other helpers read it and a SQL expression mirrors it
(a correlated subquery on the stored product rows, so a list never repeats a
product), with a test keeping the two in agreement.
Product list and detail responses carry `effective_price`,
`discount_percent`, `discount_ends_at` (the campaign's end while one
applies), `is_on_sale`, and a new `campaign` object (`id`, `name`, `slug`,
`start_at`, `ends_at`; `null` when no campaign applies). For a consumer who
cannot see an upcoming product's price these carry nothing, as for discounts.
Holders of `campaign_api.view_campaign` also get `scheduled_campaign` (the
published campaign the product is in that has not started, for "In campaign
X" in the admin); everyone else gets `null`.
`GET /api/v1/products/?campaign=<slug>` lists the products a live campaign
discounts now: the same price rule as the price itself, so a product the
campaign cannot lower (a flat amount reaching zero, no price), and upcoming
or out-of-stock ones, are left out and the list count equals the number of
discounted products. An unknown, scheduled or finished campaign lists
nothing, never the whole catalogue.

### Banners and landing page

- A campaign may link any number of **banners** (`banner_api.Banner`) and one
  **CMS page** (`cms_api.CmsPage`). A banner is visible when no active
  campaign links it, or at least one linked campaign is `LIVE` (in addition
  to the banner's own `start_at` / `end_at`), so a banner shared with a
  draft clone still shows while the original is live. A linked CMS page is
  served by the public page list, detail (`path` and `slug`), sitemap and
  navigation only under the same rule, and these checks run on every request
  after any cached payload is read, because the clock never invalidates a
  cache.
- The landing page is `GET /api/v1/campaigns/public/{slug}/`, served only
  while the campaign is `LIVE` (404 before and after). It returns the
  campaign (name, description, rule summary, start, end, linked CMS page path,
  banner ids). The storefront page at `/campaign/<slug>` shows the CMS page
  content first, then a countdown and the automatic product grid
  (`?campaign=<slug>`). A campaign with no CMS page still gets the countdown
  and the grid.
- `GET /api/v1/campaigns/public/live/` lists live campaigns (name, slug,
  `ends_at`) for the footer and the homepage; links appear when a campaign
  goes live and disappear when it ends, with no hand editing.
- Linked banners and the CMS page are never modified, unpublished or deleted
  by a campaign starting or ending: visibility is computed from the campaign
  window. A CMS page linked to a campaign (or whose subtree is) cannot be
  deleted, through the API or Wagtail Admin; like a navigation reference, the
  page-delete guard lists it in the structured `dependencies` response, and it
  cannot be acknowledged. Deleting a draft campaign clears its page link.
  Campaign slugs are lowercase, unique case-insensitively (deleted ones
  included) and never `live` or `public`.

### Campaign counts

The campaign list and detail return two counts: `product_count`, every
product the selection matched and stored, and `discounted_count`, how many of
those the campaign actually discounts (not upcoming, not out of stock, and a
price the rule or the product's override lowers above zero). It is the same
rule as the price itself, so it equals the size of
`GET /api/v1/products/?campaign=<slug>` while the campaign is live. The admin
shows `discounted_count` as the headline number.

A campaign that cannot be published because of missing dates is told which
date is missing, in words a staff user sees in the dialog ("Start now"), not
the API field name.

### Orders and invoices

`SaleItem` gets nullable `campaign` (`SET_NULL`) and `campaign_name` (a copy
of the name at the time of the order). `unit_price` stays the price paid and
`original_unit_price` the regular price. A line whose price came from a
campaign shows the campaign name next to the saving in the customer order
detail (`campaign_name` on each item), the staff sale detail and the invoice
and order summary PDF. Renaming, ending or cancelling a campaign never
changes existing orders. It is not shown in public order tracking, the
packing slip, or the order confirmation email body (the attached invoice
carries it). Orders placed before this feature, and lines priced by a
product's own discount, have no campaign.

### Who can manage campaigns

Standard model permissions for `campaign_api.Campaign`
(`view_campaign`, `add_campaign`, `change_campaign`, `delete_campaign`) plus
two dedicated permissions: `publish_campaign` (publish and refresh products)
and `cancel_campaign` ("end now"). They are independent of
`product_api.set_product_discount`, and holding one never implies another.
The public endpoints (`/campaigns/public/...`) and the `campaign` fields on
products need no permission. Raw selection, override and rule details are
returned by the staff endpoints only.

### Endpoints

| Endpoint | Purpose | Needs |
|---|---|---|
| `GET/POST /api/v1/campaigns/` (`?phase=`, `?state=`, `?search=`), `GET/PATCH /api/v1/campaigns/{id}/`, `DELETE` (draft only) | manage campaigns | `view` / `add` / `change` / `delete_campaign` |
| `POST /api/v1/campaigns/{id}/preview/` | dry-run of the selection and skip reasons | `view_campaign` |
| `POST /api/v1/campaigns/{id}/publish/` | publish (`start_now` optional) | `publish_campaign` |
| `POST /api/v1/campaigns/{id}/refresh-products/` | re-resolve the stored product list | `publish_campaign` |
| `POST /api/v1/campaigns/{id}/cancel/` | end now | `cancel_campaign` |
| `POST /api/v1/campaigns/{id}/clone/` | new draft from this campaign | `add_campaign` |
| `GET /api/v1/campaigns/public/live/`, `GET /api/v1/campaigns/public/{slug}/` | storefront | none |

## Order tracking

`GET /api/v1/sales/track/{invoice_number}/` is a public (unauthenticated)
endpoint that lets anyone look up an order by its invoice number.

- The response is a whitelist: `invoice_number`, `sale_date`,
  `created_at`, `status`, `status_label`, `subtotal_amount`,
  `discount_amount`, `tax_amount`, `shipping_amount`, `total_amount`,
  `shipping_method_snapshot` and `items` (product name, variant name,
  SKU, quantity, unit price, line total).
- **Never exposed**: customer identity and contact details,
  `shipping_address_snapshot` and `billing_address_snapshot` (contain
  name/phone/address), `notes`,
  all payment information (`payment_status`, `payment_method`, `account`
  and transactions), `idempotency_key`, `request_fingerprint`.
- Unknown, soft-deleted or missing invoice numbers return **404**; no
  distinction is leaked between "never existed" and "inactive".
- Invoice numbers are guessable (`{prefix}-YYYYMMDD-NNNNNN`, where
  the prefix is deployment-configured via
  `INVOICE_NUMBER_PREFIX_SETTINGS`, default `SALE`) and that risk
  is accepted deliberately; no throttling is applied to this endpoint.
- The customer order-confirmation email carries a **Track your order**
  button linking to the frontend route
  `/track-order/?invoice_number={invoice_number}` (built from
  `FRONTEND_BASE_URL`).

## Order invoice

`sale_api/invoice.py` renders an order as an A4 PDF (fpdf2); it is
the only place that knows the layout, so every storefront and the admin
panel get the same document (issue #928).

- `GET /api/v1/orders/{id}/invoice/` returns the signed-in customer's own
  website order (same lookup as the order detail; another customer's order
  is 404). `GET /api/v1/sales/{id}/invoice/` is for staff and needs
  `sale_api.view_sale`. Both answer `application/pdf` as an attachment
  named after the invoice number.
- The title is **Order Summary** for `PENDING` and `CANCELLED` orders (they
  never became a sale) and **Invoice** for every other status, including
  `RETURNED`; the order status is printed on the document. The rule is the
  `ORDER_SUMMARY_STATUSES` constant.
- It prints the seller block, number, date, status, payment status and
  method, bill-to and ship-to (from the order snapshots; "Same as shipping
  address" when no billing snapshot exists), the item table and the
  totals. It never prints order or customer notes, accounting data,
  idempotency fields or internal ids.
- Seller details are the company settings (see
  [Company settings](#company-settings)), with the env values as fallback:
  `INVOICE_COMPANY_NAME` (falls back to `EMAIL_FOOTER_COMPANY_NAME`),
  `INVOICE_ADDRESS`, `INVOICE_PHONE`, `INVOICE_EMAIL`, `INVOICE_TAX_ID`
  with `INVOICE_TAX_ID_LABEL`, `INVOICE_FOOTER_NOTE` and
  `INVOICE_LOGO_PATH`, each read from `INVOICE_*_SETTINGS` in `env.py`.
  Amounts use `STORE_CURRENCY`. A missing logo never blocks the PDF.
- The PDF is set with fpdf2 and text shaping (uharfbuzz) in the bundled
  Noto Sans, with Noto Sans Bengali as the fallback for characters the
  Latin font lacks, so Bengali names, addresses and product names print
  correctly (issue #932). The fonts live in `sale_api/fonts/` (SIL OFL,
  licence file alongside). Other scripts are not bundled.

## Packing slip

`sale_api/packing_slip.py` renders the list of what is in the box as an A4
PDF for staff to pack and hand to the courier (issue #940). It reuses the
invoice renderer's PDF base, fonts, address and item helpers and company
header, so Bengali text and the company logo work the same way.

- `GET /api/v1/sales/{id}/packing-slip/` needs `sale_api.view_sale`, the
  same permission as the staff invoice; there is no customer endpoint and
  no new permission. It works for every order status, and the status is
  printed.
- It prints the company header, order number, date, status, delivery method,
  the ship-to name, address and phone (the customer's `User.phone` when the
  snapshot has none), and an item table of name and variant, SKU, quantity
  and a "Packed" box, with the total item count.
- It never prints prices, discounts, tax, notes, the billing address or
  accounting data. The one amount it can print is **Cash to collect**, the
  order total, and only for a `COD` order whose payment status is `UNPAID`
  and whose status is not `CANCELLED` or `RETURNED`.

## Company settings

`meta_api.CompanySettings` (issue #937) keeps the seller's own details in
the database so authorised staff change them without a deploy: `name`,
`address`, `phone`, `email`, `website`, `tax_id_label`, `tax_id`,
`invoice_footer_note` and the `logo`.

- It is a singleton: one row, created empty on first access (`get_solo()`),
  with a database constraint as the backstop.
- Each printed value is the database value when set, else the matching env
  setting (`INVOICE_*`, `EMAIL_FOOTER_COMPANY_NAME`), else the code default
  (`meta_api.services.get_company_profile`), so existing deployments keep
  working unchanged. The invoice and the email footer share the name; the
  footer falls back to `EMAIL_FOOTER_COMPANY_NAME`, the invoice to
  `INVOICE_COMPANY_NAME`. A database logo wins over `INVOICE_LOGO_PATH`.
- `GET`/`PATCH /api/v1/company-settings/` (stored values plus the resolved
  `effective` ones) and `POST`/`DELETE /api/v1/company-settings/logo/`
  need `meta_api.manage_company_settings`; it is one permission for every
  operation, as the details appear on legal documents.
- The logo must be PNG or JPEG, at most 2 MB, and decode as the format its
  extension claims. Replacing or removing it deletes the old file.
- `GET /api/v1/company-settings/public/` is anonymous and returns only
  `name`, `website` and `logo_url`, never address, contact or tax details.

## System Builder

`system_builder_api` (issue #604) lets an admin configure two independent,
named builders (e.g. "PC Builder", "CC Builder") as a sequence of steps,
each mapped to one or more existing `category_api` categories. It is a
navigation/configuration layer, not a new product or order system:

- A `Builder` holds no business logic beyond `name`/`slug`/`description`
  and its `is_active` flag (admin activate/deactivate, via `PATCH`).
  Builders are seeded by an admin through the API/Django admin, never by a
  data migration — a migration-seeded builder would land in every
  deployment on this shared codebase (Zayrah Life, Best Computer Hub,
  bikkhato), which would be store-specific logic in disguise.
- **Builder and step slugs are always lowercase** (issue #607). They are
  matched case-sensitively in API URLs and in uniqueness checks, so the
  create/update serializers lowercase any submitted slug
  (`EcommerceBackend.core.serializers.fields.LowercaseSlugField`) before
  validating it: `Processor` is stored as `processor`, and a case-variant
  of an existing slug (`Processor` when `processor` exists in the same
  builder) is rejected as a duplicate with a 400. Auto-generated slugs
  (`slugify(name)`) were already lowercase. Existing rows are not
  migrated; lookups stay exact, so any existing mixed-case slug keeps
  resolving under its stored case.
- A `BuilderStep` belongs to one builder, has its own `display_order`,
  `is_required`, `minimum_quantity` and `maximum_quantity`.
  `minimum_quantity` must not exceed `maximum_quantity`, `maximum_quantity`
  must be at least 1 (enforced by both a serializer check and a DB
  `CheckConstraint`), and a required step's `minimum_quantity` must be at
  least 1.
- **Steps can be grouped** (issue #613). A `BuilderStepGroup` is an
  ordered heading of one builder (`name`, `display_order`, e.g. "Core
  Components", "Peripherals & Others"); a group name is unique per builder
  among active groups, case-insensitively, and `display_order` is appended
  when omitted. A step's `group` is optional and must belong to the step's
  own builder (serializer and `BuilderStep.clean()`); a step without a
  group is "ungrouped". Steps keep their own builder-wide `display_order`
  (and `reorder` action) — grouping does not renumber them. Deleting a
  group never blocks and never deletes steps: it soft-deletes the group and
  moves its steps to "no group". Admins manage groups through
  `/api/v1/system-builder/builder-step-groups/` (`*_builderstepgroup`
  permissions); the storefront reads a builder's active, ordered groups
  from the public `GET /api/v1/system-builder/builders/{slug}/step-groups/`
  and treats a step whose group is not in that list (inactive) as
  ungrouped.
- A `BuilderStepCategory` maps a step to one existing category, with
  `include_descendants` (default `True`) controlling whether products in
  that category's subcategories are pulled in too — e.g. a single "RAM"
  step can map to both a "DDR4 RAM" and a "DDR5 RAM" category, from
  different branches of the tree, and the step's product list is the union
  of both (deduplicated). A category can be mapped to more than one step,
  and a (step, category) pair cannot be mapped twice while both are active.
  A mapping can be deactivated and reactivated (`is_active` on `PATCH
  /api/v1/system-builder/builder-step-categories/{id}/`, returned by the
  list/detail responses; issue #611) without deleting it: an inactive
  mapping contributes no products to the step and does not block deleting
  the step, but it still occupies its (step, category) pair, so the same
  category cannot be added to that step again until it is deleted.
  `POST /api/v1/system-builder/builder-step-categories/` creates either one
  mapping (`category`, a single id) or several at once (`categories`, a
  list of ids, sharing one `builder_step`/`include_descendants`) — exactly
  one of the two must be given. A `categories` request is rejected as a
  whole, with no mapping created, if it repeats an id or names a category
  already mapped to that step; it does not accept `display_order` (each
  mapping is appended in the order given, same as a sequence of single
  creates, and can be reordered afterwards through the `reorder` action).
  The response is a single object for `category`, a JSON array for
  `categories`.
- **Deletion is dependency-guarded, matching `category_api.delete_category`'s
  pattern**: a `Builder` cannot be deleted while it has an active step; a
  `BuilderStep` cannot be deleted while it has an active category mapping.
  `category_api.delete_category()` itself was extended to also refuse to
  delete a category that is still mapped to an active builder step, so a
  category in active use by a builder cannot be silently pulled out from
  under it through the unrelated category API.
- **The Django admin cannot delete these models** (issue #861): the
  default admin delete cascades past the guards above, so `Builder`,
  `BuilderStep`, `BuilderStepCategory` and `BuilderStepGroup` have no admin
  delete button, bulk delete action or inline delete box. Deletion goes
  through the API.
- **A step's eligible-product list is never a superset of what checkout
  can actually sell.** `GET
  /api/v1/system-builder/builders/{slug}/steps/{step}/products/` reuses
  `product_api.services.get_storefront_product_queryset` (the same
  annotations/prefetches `ProductViewSet` uses) and additionally requires
  `current_selling_price > 0` and at most one active `ProductVariant` —
  the same ceiling `checkout_api`'s `_resolve_variant()` already enforces.
  A product with two or more active variants is excluded rather than
  surfaced as a dead-end product page the customer can't actually check
  out with.
- **System Builder never touches the cart.** The frontend resolves a
  customer's selections (product id + quantity per step) entirely on its
  own and adds each one to the existing cart through the existing,
  unmodified `cart_api` endpoints. There is no bulk/atomic add-to-cart
  endpoint, no guest-cart work and no build-validation/pricing endpoint in
  this iteration — compatibility checking between selected components
  (e.g. CPU socket, PSU wattage) is explicitly deferred to a later issue,
  since no structured per-product attribute data exists yet to validate
  against (`Product.specifications` is free-text, not key/value data).

## SMS

SMS goes through `sms_api` (issue #632). This first step is the gateway
and a staff test send; login codes and order messages will use the same
`SmsService.queue()` later.

- Every SMS is one `SmsLog` (one recipient) created `PENDING` and sent by
  the Celery worker after the transaction commits. The worker claims it
  `PENDING -> PROCESSING`, so the task never sends one SMS twice.
- `SENT` means the gateway **accepted** the message. Whether it reached
  the handset is the gateway's delivery report:
  `POST /api/v1/sms-logs/{id}/check-status/` (`check_sms_delivery`) fetches
  it and stores it raw in `delivery_report`. Delivery reports are not
  polled automatically yet, because the provider has not documented their
  format.
- Retries (3, a minute apart) happen only when a resend cannot deliver
  the message twice: the request provably never reached the gateway (a
  connect timeout or a refused/unresolvable connection), an HTTP 5xx,
  or the Songbird statuses `101` (internal error) and `137` (TPS limit). A
  read timeout, or a connection that dropped or was reset after connecting,
  is **never** retried, because the gateway may already have accepted the
  message (issue #864). Every other refusal fails the log with the
  gateway's status, text and, when Songbird gives one, its
  `StatusDescription` reason, e.g.
  `Gateway refused the message: -59 REJECTD (IP Not Allowed)` (issue #661).
  The full answer stays in `provider_response`.
- A log stuck `PROCESSING` for 15 minutes is failed, never resent; a log
  stuck `PENDING` is re-dispatched at most 3 times.
- Recipients are stored in the normalised phone form
  ([Phone numbers](#phone-numbers)); the Songbird adapter converts them to
  `8801XXXXXXXXX` itself.
- `POST /api/v1/sms-logs/send-test/` (`send_test_sms`) queues one `TEST`
  SMS to the given phone (default text: "Test message from
  <FRONTEND_BASE_URL>."). `GET /api/v1/sms-logs/` and `/{id}/` need
  `view_smslog`. There is no create, update or delete.
- `GET /api/v1/sms-logs/?status=` takes one status or several,
  comma-separated (`3,4` = Sent and Failed; 1 Pending, 2 Processing,
  3 Sent, 4 Failed); an unknown value is a 400 (issue #761).
- **SMS summary cards (issue #764).** `GET /api/v1/sms-logs/summary/`
  (`view_smslog`) counts the log by status (total, pending, processing,
  in progress = pending + processing, sent, failed); it follows the list's
  `campaign`, `sms_type`, `provider` and `search` filters but ignores
  `status`. `GET /api/v1/sms-campaigns/summary/` (`view_smscampaign`)
  returns campaigns by status, the earliest scheduled send and the
  messages sent by campaigns (never welcome, verification or test SMS).
  Both take `period`: `today` (since midnight in `SMS_CAMPAIGN_TIMEZONE`),
  `7d` (default) and `30d` (rolling windows ending now), or `all`; anything
  else is a 400. The window applies to messages (by creation time), not to
  the campaign counts. Failure rate = failed / (sent + failed) in percent,
  `null` while nothing has finished, so queued messages never skew it.
- **Lists and do-not-message summaries (issue #767).**
  `GET /api/v1/sms-contact-lists/summary/` (`view_smscontactlist`) returns
  the number of active imported lists and of numbers in them (a number in
  two lists counts twice; deleted lists are excluded).
  `GET /api/v1/sms-do-not-message/summary/` (`view_smsdonotmessage`) returns
  the numbers on the do-not-message list and the active customers who opted
  out of promotional SMS. Neither takes a `period`; they are current totals.
- **Welcome SMS (issue #692).** A self sign-up (`POST /api/v1/auth/register/`)
  queues one `WELCOME` SMS to the signup phone: "Welcome to <store address>,
  <first name>! Your account is ready.", exactly where the welcome email is
  sent. Staff-created customers and checkout send none (they get no welcome
  email either). Queueing it never fails the sign-up.
- An SMS starts with the store address, `FRONTEND_BASE_URL_SETTINGS` (the
  same setting the signup email links use, trailing slash removed; falls
  back to `PROJECT_NAME_SETTINGS` when blank), through `sms_sender_label()`.
- The message is stored as sent. A type that carries a secret (a
  verification code) passes a `redacted_message` to `SmsService.queue`:
  the real text is only used to send, the API (`/api/v1/sms-logs/`) shows
  the redacted copy from the start, and once the log is `SENT` or `FAILED`
  the stored message is replaced by it (a 10-minute sweep covers a log that
  ended without the send task).

### Phone verification

Issue #681. A user verifies the phone on their account (`User.phone`) with
a code sent by SMS, like email verification.

- `POST /api/v1/auth/phone-verification/request/` (signed in) sends a
  6-digit code to the user's phone; `POST .../confirm/` with `{code}`
  verifies it; `GET .../status/` returns `{phone, phone_verified}`.
- Only on request: nothing is sent at signup, because each SMS costs credit.
- One `PhoneVerification` per code (`sms_api`): user, the phone it was sent
  to, a keyed hash of the code (never the code), expiry, wrong-attempt
  count and `verified_at`. Nothing is added to `User`: a phone is verified
  when a verified record exists for the user's *current* `User.phone`, so
  changing the phone makes it unverified again (changing it back finds the
  earlier record).
- The code is valid 10 minutes; 5 wrong attempts lock it and a new code is
  needed; a new code can be requested after 2 minutes and at most 5 per
  hour; a new code replaces the previous one. A phone that is already
  verified cannot request a code. The endpoints are also throttled per user.
- The code is a secret: the SMS log shows a redacted copy (see
  [SMS](#sms)), never the code.
- `phone_verified` is returned by `/api/v1/users/me/`, the user list and
  detail, and the customer detail (for `User.phone`, not the profile's own
  phone), so the storefront and admin can show a badge.
- **History for staff (issue #683).** `GET /api/v1/phone-verifications/`
  (and `/{id}/`; read-only, paginated, newest first, `?user=<id>`) needs the
  standard model permission `sms_api.view_phoneverification`, which an admin
  assigns to a role. Each row has the user, the phone the code was sent to,
  wrong attempts, expiry, `verified_at`, the sent time and a `status`:
  `VERIFIED`, `LOCKED` (5 wrong attempts), `EXPIRED` or `PENDING`. The code
  and its hash are never returned. The customer detail returns `user_id` so
  the customer page can ask for that customer's history (customers are not
  in `/api/v1/users/`). The same records are listed read-only in the Django
  admin (`/admin/` > Sms_Api > Phone verifications), without the hash.
- Verification gates nothing (login, checkout, orders), like email today.
  Phone login and verifying address phones or `CustomerProfile.phone` are
  out of scope.

---

## Email campaigns

An admin email-campaigns feature, mirroring [SMS](#sms) and its templates,
contact lists, do-not-message list and campaigns, for the email channel.
Transactional email (verification, password reset, order emails) is
unaffected and keeps using `EMAIL_TEMPLATE_REGISTRY` (see [Emails](#emails)).

### Email templates

First step (issue #781): reusable subject + HTML body an email campaign
can start from (`email_api.EmailTemplate`).

- A template has a name, subject and body. The name is unique
  case-insensitively, spaces collapsed, and a deleted template keeps its
  name taken. Delete is a soft delete (`is_active`); there is no restore
  yet.
- Placeholders: `{first_name}`, `{full_name}` and `{store}` (the store
  address, `FRONTEND_BASE_URL`, as in the SMS templates). A customer
  without a name gets `Customer`. Anything else in braces, an unbalanced
  `{`/`}`, a subject over 255 characters or a body over 50,000 characters
  is rejected when saving. Rendering is plain substitution, never
  `str.format` or Django's `Template()`, so an admin-authored body cannot
  reach attributes or execute template tags, and a name that itself
  contains `{store}` is not expanded.
- API `/api/v1/email-templates/`: standard model permissions
  (`email_api.view/add/change/delete_emailtemplate`); search by name,
  subject or body. `POST /api/v1/email-templates/preview/` renders a
  sample subject/body for a sample name; it sends and saves nothing.
- Templates are for **promotional** campaigns (next issues). They do not
  change transactional email, which keeps its own registry-backed text.

### Email do-not-message list

Second step (issue #783): addresses that must never get promotional
email (`email_api.EmailDoNotMessage`), mirroring
[SMS do-not-message](#imported-contact-lists-and-the-do-not-message-list).

- Stored canonically (stripped, lower-cased), so the same address always
  matches whatever case it is sent or imported in.
- The opt-out flag is **shared with SMS**: `CustomerProfile`'s
  `sms_marketing_opt_out` (see [Promotional SMS
  opt-out](#promotional-sms-opt-out)) covers both channels — there is no
  separate email-only opt-out. An opted-out customer is skipped for both
  promotional SMS and promotional email campaigns.
- API `/api/v1/email-do-not-message/`: standard model permissions
  (`email_api.view/add/delete_emaildonotmessage`); search by address or
  note; no update. `GET .../summary/` returns blocked addresses and
  active customers who opted out (the same opted-out count the SMS
  summary reports, since the flag is shared).
- Never affects transactional email (verification, password reset, order
  emails).

### Email contact lists

Third step (issue #785): imported email contact lists usable as a
campaign audience (`email_api.EmailContactList` + `EmailContact`),
mirroring [Imported contact lists and the do-not-message
list](#imported-contact-lists-and-the-do-not-message-list).

- A list has a name (unique case-insensitively), a source and
  `consent_confirmed`; one imported address (canonical form: stripped,
  lower-cased) and an optional name per contact. Delete is a soft delete
  and removes the contacts (sent campaign history keeps its own copy of
  the address, unaffected).
- Import: a CSV or `.xlsx` file, or pasted text. The header row is
  optional — `email`/`e-mail`/`mail` for the address column, `name` for
  the name column; without one, the first column is the address and the
  second the name. One parser serves both the preview and the real
  import, so they can never disagree.
- Unlike the SMS import, there is **no "leading zero" recovery option**:
  that is a phone-only ambiguity (a spreadsheet dropping a leading 0)
  with no email equivalent.
- An import skips addresses already on the [do-not-email
  list](#email-do-not-message-list) and addresses already in the list
  (when appending); it reports how many belong to existing customers
  (the customer account wins when a campaign is sent).
- API `/api/v1/email-contact-lists/`: standard model permissions
  (`email_api.view/add/change/delete_emailcontactlist`) — creating a
  list needs `add`, appending addresses needs `change`. Importing needs
  `consent_confirmed: true`.
  `POST .../import-preview/` (list-level) and
  `POST .../{id}/import-preview/` (for appending) report what an import
  would do without saving. `POST .../{id}/import/` appends addresses.
  `GET .../{id}/contacts/` lists a list's addresses (`?search=`).
  `GET .../summary/` returns the number of active lists and the
  addresses in them.

### Email log and test send

Fourth step (issue #787): the read-only admin surface for `EmailLog`
that SMS already has, mirroring `SmsLogViewSet`, plus a registry bypass
campaign sending needs.

- **Registry bypass.** `EmailType.CAMPAIGN` and `EmailType.TEST` are not
  in `EMAIL_TEMPLATE_REGISTRY`: their subject and body are admin-authored
  text (an `EmailTemplate`, already placeholder-rendered, or a typed
  test message), not a static Django template file. `EmailService`
  carries the rendered HTML/text on the log's `metadata` at creation
  time and sends that directly, never through `render_to_string()` or
  Django's `Template()`. Every other `EmailType` is unaffected and still
  resolves through the registry as before.
- API `/api/v1/email-logs/`: read-only list/retrieve
  (`email_api.view_emaillog`); `?status=` takes one or several
  comma-separated statuses, an unknown one is a 400, same as SMS.
  `POST .../send-test/` (new `email_api.send_test_email` permission)
  queues one `TEST` email to `recipient` (default subject/body: a short
  test message); `GET .../summary/` counts by status in a `period`
  window (`today`, `7d` default, `30d`, `all`), same shape as the SMS
  log summary.
- **No `check-status` action.** Unlike the SMS gateway, direct SMTP has
  no delivery-report endpoint to poll, so there is nothing to mirror
  here: `SENT` only means the server accepted the message for delivery.

### Email campaigns (bulk send)

Fifth and final step (issue #789): one promotional email sent to many
customers, batch by batch (`email_api.EmailCampaign`), mirroring [bulk
SMS campaigns](#sms-campaigns) closely; differences are called out
below. There is no `sender_type`: that is an SMS masked/non-masked
gateway concept with no email equivalent.

- **Subject/body:** copied from a template (or typed) when the campaign
  is created, so a later template edit never changes it. Same
  placeholders and validation as [email templates](#email-templates). A
  `DRAFT` or `SCHEDULED` campaign can be edited; once `SENDING`,
  `COMPLETED` or `CANCELLED` it is locked, exactly as SMS campaigns are.
- **Audience:** all customers, customers chosen by hand, or none
  (imported lists only) (`audience_type`). Eligible means an active
  customer with an email address (`User.email` — `CustomerProfile` has
  no separate email field, so there is no "two forms of the same
  address" case the way SMS has `User.phone`/profile phone) who has not
  opted out of promotional email. **One email per distinct address**:
  the lowest customer id wins over an imported contact with the same
  address, and a customer always wins over a contact. Skips are counted
  by reason (`OPTED_OUT`, `NO_EMAIL`, `INVALID_EMAIL`, `DUPLICATE`,
  `DO_NOT_MESSAGE`, `INACTIVE` for customers chosen by hand).
- **Opted out:** the opt-out flag is the same
  `CustomerProfile.sms_marketing_opt_out` [shared with
  SMS](#email-do-not-message-list) — unsubscribing from one channel
  unsubscribes from both, by the user's own design decision, not a
  per-channel preference. A non-customer address instead goes on the
  [do-not-email list](#email-do-not-message-list).
- **Snapshot, batch sending, stalled detection:** identical in shape to
  SMS — `EmailCampaignRecipient` rows at start, a Celery Beat dispatcher
  (`dispatch-email-campaigns`) turning the next
  `EMAIL_CAMPAIGN_BATCH_SIZE` (default 100) pending recipients into
  `EmailLog`s (type `CAMPAIGN`) every `EMAIL_CAMPAIGN_BATCH_INTERVAL`
  seconds (default 60), re-checking opt-out/do-not-email per batch, and
  `EMAIL_CAMPAIGN_STALL_AFTER` (default 300) stall detection
  (`stalled`/`overdue_seconds` on list/detail, `stalled` count on the
  summary). All state is in the database, so a restart resumes without
  resending.
- **Send now or schedule, cancel, preview, test send, progress:** same
  shape as SMS (`POST .../send/`, `.../cancel/`, `GET .../preview/`,
  `POST .../test-send/`, `pending`/`in_progress`/`sent`/`failed`/
  `skipped`/`cancelled` counts, `GET /api/v1/email-logs/?campaign=<id>`).
  `scheduled_at` without an offset is read in `SMS_CAMPAIGN_TIMEZONE`
  (default `Asia/Dhaka`), the same store-timezone setting email
  campaigns already use for their "today" summary window — there is no
  separate `EMAIL_CAMPAIGN_TIMEZONE`, deliberately, same as the summary.
- **One-click unsubscribe (RFC 8058):** every campaign (and campaign
  test-send) email carries a `List-Unsubscribe` + `List-Unsubscribe-Post:
  List-Unsubscribe=One-Click` header, and a footer link in the body, both
  built from a signed token (`email_api.services.unsubscribe`) naming the
  address — no login or lookup needed to verify it. The token **never
  expires** (issue #792): it only names an address and does nothing else,
  and an old email's link must keep working. `GET/POST /api/v1/email/unsubscribe/` is public
  and unauthenticated (`?token=`): `GET` returns the address for a
  confirmation page to show; `POST` applies the unsubscribe (the shared
  opt-out flag for a matching customer, a do-not-email entry otherwise)
  and is what a mail client's one-click button calls directly. The
  header's URL uses `API_BASE_URL_SETTINGS` (this backend's own public
  host — it is a separate domain from the frontend in production, see
  `NUXT_PUBLIC_API_BASE`); unset, campaign email simply goes out with no
  `List-Unsubscribe` header, since there is no other host to build one
  from. The storefront confirmation page itself
  (`bestcomputerbub.com`'s `/unsubscribe/`) is a separate, frontend-repo
  task; until it ships, the footer link 404s but the one-click header
  endpoint works on its own, since a mail client posts to it directly.
- **Permissions:** standard model permissions
  (`view/add/change_emailcampaign`) for create, read and edit; the
  separate `email_api.send_email_campaign` for send, schedule, cancel
  and test send.
- **Safe to send (issue #792):** starting, scheduling or test-sending is
  refused while `FRONTEND_BASE_URL` is empty (the footer link would be
  broken); with `API_BASE_URL` empty it only warns (preview and the start
  response) that the one-click header is left off. In the HTML body
  `{first_name}`, `{full_name}` and `{store}` are HTML-escaped, so a name
  like `<b>x</b>` shows as text; the text part is built from the HTML
  with entities decoded, and the subject is collapsed to one line.
- **No duplicate sends (issue #792):** the send task retries only when the
  message was certainly not accepted (the SMTP server could not be
  reached, or answered with a temporary 4xx refusal). A timeout or
  disconnect after the connection was made, any other error, or a failure
  to record a sent email never causes a resend: the log is marked `FAILED`
  ("not resent: the server may already have accepted it") or stays for the
  stale-log recovery, which already fails rather than resends. This
  applies to every email type.
- Needs Celery Beat **and** a worker, same as SMS campaigns.

---

## Permissions

Protected endpoints require authentication.

Existing permission patterns should be reused.

### Customers overview

Issue #733. `GET /api/v1/customers/reports/overview/` feeds the summary
cards on `/admin/customers` and needs `customer_api.view_customerprofile`
and `sale_api.view_sale` (it reveals order counts). It covers the active
customer profiles (`is_active`), every channel, and does not follow the
list's filters.

- **Total** and **new** in the last 7 and 30 days, by registration time
  (`User.date_joined`, issue #795).
- **Ordering customers**: at least one *qualifying* order, an active order
  in any status except `CANCELLED` and `RETURNED` (the same definition as
  the product-review rule). **Conversion rate** = ordering / total.
- **Repeat customers**: two or more qualifying orders. **Repeat rate** =
  repeat / *ordering* customers, not / all customers.
- **Reachable**: a valid phone (`User.phone`, the shared phone rule, as in
  the list's `phone_valid` filter) **or** a valid email (`name@domain.tld`
  shape). The valid-phone and valid-email counts and rates are returned too.
- Rates are percentages with one decimal, out of all customers unless noted,
  and `null` when there is nothing to divide by.

### Changing a customer's phone

Issue #731. A customer's phone is `User.phone`, also a login credential, so
changing it is its own action, separate from the customer update:
`PATCH /api/v1/customers/{id}/phone/` with `{"phone": ...}`, permissions
`customer_api.view_customerprofile` and `customer_api.change_customer_phone`
(`change_customerprofile` alone is not enough). It changes `User.phone` and
nothing else.

- The number must match the stored form (`USER_PHONE_PATTERN_SETTINGS`,
  separators are removed) and belong to no other user.
- A phone can be replaced, never cleared; a blank value is refused.
- Refused (400) for a staff or owner account (their phone is managed in
  Users) or a deleted account. A customer cannot use it on themselves.
- Verification is tied to the current phone, so the new number starts
  unverified; no code is sent.
- `CustomerProfile.phone` is not changed; the customer list and detail do
  not read it (issue #726).
- Sending the same number again succeeds and changes nothing.

### Converting a customer to staff

Issue #677. Customers, staff and owners share `User`; the role is
`User.role`. `POST /api/v1/customers/{id}/convert-to-staff/` (permission
`customer_api.convert_customer_to_staff`) changes `CUSTOMER` to `STAFF` and
nothing else:

- The customer profile, orders, cart, addresses, phone and password are
  kept, so the person stays in `/admin/customers` and also appears in
  `/admin/users`.
- No role (group) is assigned: the new staff member has no access until an
  admin assigns a role. A customer with no password (created by staff or as
  a guest) keeps an unusable password and sets one through "forgot
  password".
- One-way: there is no staff to customer conversion.
- Refused (400) when the account is already staff or owner, or when the
  user or the customer profile is inactive or deleted.
- The customer detail returns the account's `role`, so a client can hide the
  action once converted.

### Custom model permissions

Some actions require a dedicated permission on top of authentication.

User (`user_api.User`):

- `change_user_email`
- `change_user_username`
- `change_user_password`
- `assign_user_role`
- `remove_user_role`

Customer profile (`customer_api.CustomerProfile`):

- `convert_customer_to_staff` - required by `POST /api/v1/customers/{id}/convert-to-staff/`
- `change_customer_phone` - required (with `view_customerprofile`) by `PATCH /api/v1/customers/{id}/phone/`

Campaign (`campaign_api.Campaign`, issue #959):

- `publish_campaign` - required by `POST /api/v1/campaigns/{id}/publish/` and `.../refresh-products/`
- `cancel_campaign` - required by `POST /api/v1/campaigns/{id}/cancel/`

Product (`product_api.Product`):

- `set_product_discount` - required by every product discount endpoint (`PUT`/`DELETE /api/v1/products/{id}/discount/`, `POST .../bulk-set-discount/` and `.../bulk-remove-discount/`, issue #955) and the only way to see a product's raw discount settings. `change_product` does not grant it and the normal product update ignores the discount fields.
- `view_product` - required by `GET /api/v1/products/reports/restock-insight/` (issue #873). The report shows stock on hand and units sold, and used to need only a signed-in user, so a self-registered customer could read it.

Analytics (`analytics_api.VisitorHeartbeat`):

- `view_analytics_report` - required by `GET /api/v1/analytics/live-visitors/` and `GET /api/v1/analytics/traffic/` (issue #872). Both used to need only a signed-in user, so a self-registered customer could read them. The visitor `heartbeat` stays public.

Category (`category_api.Category`):

- `mark_category_as_menu` - required by `POST /api/v1/categories/{id}/mark-as-menu/`
- `remove_category_from_menu` - required by `POST /api/v1/categories/{id}/remove-from-menu/`

Menu visibility of a category can only be changed by a user holding the
matching permission, whichever endpoint it comes through: the single
`mark-as-menu`/`remove-from-menu` actions, `POST /api/v1/categories/bulk-menu-update/`
(`show_in_menu: true` needs `mark_category_as_menu`, `false` needs
`remove_category_from_menu`), and a `show_in_menu` value that changes the
stored one on create or update. Holding one of the two permissions does not
grant the other. Superusers hold every permission implicitly.

Category writes require the standard model permissions (issue #835), the
same as the endpoints fixed in #626; before, any signed-in user, including a
self-registered CUSTOMER, could create, edit, delete and reorder categories:

- `POST /api/v1/categories/` - `add_category`
- `PUT`/`PATCH /api/v1/categories/{id}/` - `change_category`
- `DELETE /api/v1/categories/{id}/` - `delete_category`
- `reorder`, `featured/reorder`, and the featured-icon upload (`POST`) and
  removal (`DELETE`, both on `/api/v1/categories/{id}/featured-icon/`) -
  `change_category`. An icon cannot be removed while its category is
  featured, or when it has none (issue #840).

Reads (list, retrieve, roots, children, path, price-range, featured) are
unchanged, and so are the featured actions with their own permissions
(`mark_category_as_featured`, `remove_category_from_featured`).

#### Deleting categories in bulk

`POST /api/v1/categories/bulk-delete/` (`delete_category`, issue #837) takes
`{"ids": [...], "dry_run": false}` with 1-100 ids. It applies the single
delete rule to each category on its own, through the same function
(`get_category_delete_blockers`), so a category cannot be deleted while it is
featured, or while it has an active subcategory, product, blog post,
supplier or System Builder step mapping. Inactive or soft-deleted
dependencies do not block.

- One blocked category never blocks the others; the response lists
  `deleted`, `skipped` (with every reason per category, in the single-delete
  messages) and `not_found` (unknown or already deleted ids), plus counts.
- Children are processed before their parents, so a parent selected together
  with all of its deletable children is deleted as well. A parent with an
  unselected, or blocked, active child stays blocked (`subcategories`).
- Each category is locked and re-checked inside its own transaction, then
  soft-deleted like the single delete.
- `dry_run: true` returns the same report and deletes nothing, so the admin
  can preview the result.

Content Security (`content_security_api`):

- `run_content_scan` (on `ContentScan`) - required by
  `POST /api/v1/content-security/scans/` and
  `POST /api/v1/content-security/scans/{id}/rescan/`
- `review_content_scan_finding` (on `ContentScanFinding`) - required by
  `POST /api/v1/content-security/findings/{id}/review/`
- `resolve_content_scan_finding` (on `ContentScanFinding`) - required by
  `POST /api/v1/content-security/findings/{id}/resolve/`

Price Watch (`price_watch_api`):

- `refresh_competitor_prices` (on `CompetitorProductLink`) - required by
  `POST /api/v1/price-watch/product-links/{id}/refresh/`, which queues a
  background fetch. The remaining price-watch endpoints use Django's
  standard view/add/change/delete permissions.

Request Logs (`request_log_api.RequestLog`):

- `view_requestlog` (Django's own) - required by
  `GET /api/v1/request-logs/` and `GET /api/v1/request-logs/{id}/`
- `view_request_log_request_payload` - reveals `request_body` and
  `form_fields` on the detail response
- `view_request_log_response_payload` - reveals `response_body`
- `view_request_log_error_details` - reveals `error_details`
- `view_request_log_traceback` - reveals `traceback`

The four payload permissions are additive on top of `view_requestlog`.
Basic access shows the technical picture - endpoint, route pattern, status,
duration, timestamp, user, error message and exception type - and omits the
payload fields entirely rather than blanking them, so a withheld payload
cannot be mistaken for an empty one.

Review (`review_api.Review`):

- `approve_review` - required by `POST /api/v1/reviews/{id}/approve/`
- `reject_review` - required by `POST /api/v1/reviews/{id}/reject/`
- `view_review` (Django's own) - required by `GET /api/v1/reviews/` and
  `GET /api/v1/reviews/{id}/`

Holding one moderation permission does not grant the other.

Blog (`blog_api.BlogPost`):

- `publish_blog_post` - required by
  `POST /api/v1/blog/posts/{id}/publish/`
- `unpublish_blog_post` - required by
  `POST /api/v1/blog/posts/{id}/unpublish/`

The blog is driven by Django model permissions through
`ModelPermissionAccess`, so view, add, change and delete are granted
independently, and the two publication permissions are independent of all of
them and of each other. A user holding `add_blogpost` can therefore write
posts without being able to put them live — which is why creating always
produces a draft. Publishing does not require `view_blogpost`: a publisher
reaches the draft through the publish endpoint itself, while `view_blogpost`
is what lets a caller *browse* drafts. Reading published posts and blog tags
needs no permission at all.

The rule-management endpoints (`keyword-rules`, `domain-rules`,
`html-tag-rules`, `html-attribute-rules`, `redirect-rules`,
`hidden-content-rules`, `obfuscation-rules`) are driven entirely by Django
model permissions through `ModelPermissionAccess`, so a role can be given
control of one rule type without the others. Reading scans and findings
requires authentication only. Nothing in this app is publicly readable.

System Builder (`system_builder_api.Builder`/`BuilderStep`/
`BuilderStepCategory`): `list`/`retrieve` on builders, the `steps` action,
and the step product-listing endpoint are all public (`AllowAny`) - a
guest can fully browse and configure a build with no account. Every write
action on all three viewsets requires Django model permissions through
`ModelPermissionAccess` (`add_builder`, `change_builderstep`,
`delete_builderstepcategory`, etc.), and `reorder` on `BuilderStep`/
`BuilderStepCategory` is mapped to the model's `change_*` codename rather
than the `add_*` codename `ModelPermissionAccess` would otherwise infer
from the action's `POST` method, via each ViewSet's `custom_permissions`.
`BuilderStepCategoryViewSet` has no public action at all - customers never
see raw category mappings, only the products a step resolves to.

Back-office endpoints that previously fell back to plain `IsAuthenticated`
(issue #626) now require Django model permissions through
`ModelPermissionAccess`, the same as the apps above, so a self-registered
CUSTOMER account - which is authenticated but holds no model permissions -
cannot reach them:

- `sale_api.Sale`: every `SaleViewSet` action requires the matching
  `view_sale`/`add_sale`/`change_sale`/`delete_sale`, except
  `mark_cod_paid` (`collect_sale_payment`, unchanged) and the public
  `track/{invoice_number}/` lookup.
- `product_api.Product`: `list`/`retrieve` and the review/variant/category
  sub-resources stay exactly as they were (public or customer-facing);
  only `create`/`update`/`partial_update`/`destroy` now require
  `add_product`/`change_product`/`delete_product`.
- `product_api.ProductVariant`, `supplier_api.Supplier`,
  `account_api.ChartOfAccount`, `inventory_api.InventoryMovement`,
  `shipping_api.ShippingMethod`, `shipping_api.ShippingRate`: fully staff
  endpoints, every action gated by the matching model permission.
- `shipping_api.ShippingZone`: `list`/`retrieve`/`create`/`update`/
  `partial_update`/`destroy` require the matching model permission;
  `available` (the checkout zone picker) stays `IsAuthenticated` only, as
  any customer must be able to call it.

Purchases and accounting transactions (issue #927) were missed by #626 and
also fell back to plain `IsAuthenticated`. They now use `ModelPermissionAccess`
too, with no new permission:

- `purchase_api.Purchase` (`/api/v1/purchases/`): `list`/`retrieve` need
  `view_purchase`, `create` `add_purchase`, `update`/`partial_update`
  `change_purchase`, `destroy` `delete_purchase`. The `confirm` and `cancel`
  actions are mapped through `custom_permissions` to `change_purchase`
  (they change an existing purchase, not add one).
- `transaction_api.AccountingTransaction` (`/api/v1/transactions/`): the same
  view/add/change/delete mapping on `view_`/`add_`/`change_`/`delete_`
  `accountingtransaction`; the `post` action (posting a draft) requires
  `change_accountingtransaction`; `statuses` and `types` are reads and need
  `view_accountingtransaction`.
- Staff roles (groups) that used these endpoints without holding these
  permissions must be granted them when this ships.

Payment methods (issue #950) were also missed by #626 and fell back to plain
`IsAuthenticated`, so a self-registered customer could create, edit and delete
them. `sale_api.PaymentMethod` (`/api/v1/payment-methods/`) now uses
`ModelPermissionAccess`, with no new permission: `list`/`retrieve` need
`view_paymentmethod`, `create` `add_paymentmethod`, `update`/`partial_update`
`change_paymentmethod`, `destroy` `delete_paymentmethod`. No storefront or
checkout flow reads this endpoint (checkout creates the COD method through
services), so reads are staff-only too. Staff roles (groups) that manage
payment methods must be granted these permissions when this ships.
