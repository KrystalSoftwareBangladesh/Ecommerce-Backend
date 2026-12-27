# Domain Model

Describes the **current implementation**, verified against the models in the
repository. Business rules that govern these entities are in
[business-rules.md](business-rules.md).

---

## Apps and their responsibility

| App | Responsibility | Models |
|---|---|---|
| `user_api` | Accounts, authentication, roles (Django `Group`s), permissions; `User.phone` is optional and unique (issue #669) | `User` |
| `customer_api` | Customer profile attached to a user account, saved billing/shipping addresses | `CustomerProfile`, `CustomerAddress` |
| `category_api` | Hierarchical product categorisation, storefront menu, bulk import | `Category` |
| `product_api` | Catalogue: products (incl. the availability flags `is_out_of_stock` / `is_upcoming`), variants, price history, brands, images, structured attributes | `Product`, `ProductVariant`, `ProductPriceHistory`, `Brand`, `ProductImage`, `Attribute`, `AttributeValue`, `ProductAttributeValue` |
| `origin_api` | Hierarchical country/region of origin | `Origin` |
| `supplier_api` | Suppliers and their category coverage | `Supplier` |
| `inventory_api` | Auditable stock movement ledger | `InventoryMovement` |
| `purchase_api` | Purchases from suppliers, stock in | `Purchase`, `PurchaseItem` |
| `sale_api` | Sales, sale lines, payment methods, stock out | `Sale`, `SaleItem`, `PaymentMethod` |
| `account_api` | Chart of accounts (double-entry) | `ChartOfAccount` |
| `transaction_api` | Accounting journal: transactions and their debit/credit lines | `AccountingTransaction`, `AccountingTransactionLine` |
| `review_api` | Product reviews with moderation | `Review` |
| `product_question_api` | Product questions asked by customers or guests and answered by staff, plus staff-written FAQs (issue #628) | `ProductQuestion` |
| `wishlist_api` | Per-user product wishlist | `Wishlist` |
| `cart_api` | Shopping cart and cart lines | `Cart`, `CartItem` |
| `meta_api` | Choice/enum lookups for clients (currently moderation statuses) and the read-only sitemap URL feed | *(none)* |
| `content_security_api` | Content Security Scanner: configurable detection rules, scan results and findings for migrated content | `KeywordRule`, `DomainRule`, `HtmlTagRule`, `HtmlAttributeRule`, `RedirectRule`, `HiddenContentRule`, `ObfuscationRule`, `ContentScan`, `ContentScanFinding` |
| `request_log_api` | API request logging and observability: one immutable record per HTTP request | `RequestLog` |
| `blog_api` | Editorial content: posts with their publication lifecycle, blog tags, SEO metadata | `BlogPost`, `BlogTag` |
| `email_api` | Transactional email delivery and its log, email verification, internal order notification recipients, and bulk promotional email campaigns with their templates, do-not-message list, imported contact lists and one-click unsubscribe (issues #781, #783, #785, #787, #789) | `EmailLog`, `EmailTemplate`, `EmailDoNotMessage`, `EmailContactList`, `EmailContact`, `EmailCampaign`, `EmailCampaignRecipient`, `EmailVerification`, `OrderNotificationRecipient` |
| `sms_api` | SMS delivery through a provider adapter (Songbird Telecom, or a logging console provider) and its log (issue #632); phone verification codes (issue #681) | `SmsLog`, `PhoneVerification`, `SmsTemplate`, `SmsCampaign`, `SmsCampaignRecipient`, `SmsContactList`, `SmsContact`, `SmsDoNotMessage` |
| `cms_api` | Wagtail CMS: pages and global sections with draft/publish lifecycle, revisions and rollback (issue #463) | `CmsPage`, `CmsPageSection`, `CmsSection` |
| `system_builder_api` | PC/CC system builder configuration: named builders, their ordered steps, and each step's mapping onto existing `category_api` categories (issue #604) | `Builder`, `BuilderStepGroup`, `BuilderStep`, `BuilderStepCategory` |
| `price_watch_api` | Competitor price tracking: competitor product pages linked to our products, background price fetching with rate limits and a per-domain circuit breaker, and the immutable fetch history (issue #808) | `Competitor`, `CompetitorProductLink`, `CompetitorPriceSnapshot` |
| `analytics_api` | Admin Analytics page support: anonymous visitor presence (for a live-visitor count) and a Google Analytics 4 traffic/conversion/geography report read live from GA4, not stored (issue #832) | `VisitorHeartbeat` |
| `campaign_api` | Sales campaigns (issues #957, #959): a named, scheduled promotion that applies one discount rule to many products, with optional banners and a CMS landing page; a stored product list; one published campaign per product at a time | `Campaign`, `CampaignSelection`, `CampaignProduct` |

There is **no `Order` model** — a completed customer purchase is a `Sale`.
There is **no standalone SEO model**: blog SEO fields live on `BlogPost`
itself, and `meta_api` only reads slugs for the sitemap; it stores no SEO
metadata.

## Relationships

```text
User 1──1 CustomerProfile
CustomerProfile 1──* CustomerAddress   (address_type BILLING/SHIPPING)
CustomerAddress ──> ShippingZone       (shipping_zone, FK, nullable, SET_NULL —
                                        delivery area chosen at checkout)
User *──* Group (roles)          User created_by/updated_by ──> almost every model

Category ──┐ self-FK parent (hierarchy, display_order, show_in_menu); slug unique across all categories, case-insensitive
Origin   ──┘ self-FK parent

Product *──* Category
Product   ──> Origin            (FK, nullable)
Product 1──* ProductVariant     (sku; a product with none gets a default `P-<id>` variant at its first storefront sale)
Product 1──* ProductImage       (stores width/height resolution, set at write time)
Product 1──* ProductPriceHistory
Product          (carries one optional discount: discount_type, discount_value,
                  discount_starts_at, discount_ends_at; effective price is
                  computed, never stored)
Product 1──* ProductAttributeValue *──1 AttributeValue *──1 Attribute

Competitor 1──* CompetitorProductLink ──> Product  (one active link per
                                        product+competitor; linking never
                                        fetches)
CompetitorProductLink 1──* CompetitorPriceSnapshot (immutable fetch
                                        history - failures included)

Brand                            (standalone — no FK to Product; see note)

Supplier *──* Category
Purchase  ──> Supplier
Purchase  ──> ChartOfAccount
Purchase  ──> AccountingTransaction        (accounting_transaction)
Purchase  ──> AccountingTransaction        (cancellation_transaction)
Purchase 1──* PurchaseItem ──> ProductVariant

RequestLog ──> User              (FK, nullable, SET_NULL — anonymous ok)

Sale      ──> CustomerProfile
Sale      ──> PaymentMethod ──> ChartOfAccount (default_account)
Sale      ──> ChartOfAccount
Sale      ──> AccountingTransaction        (accounting_transaction)
Sale      ──> AccountingTransaction        (return_transaction)
Sale      ──> AccountingTransaction        (collection_transaction — storefront COD collection)
Sale   1──* SaleItem ──> ProductVariant   (unit_price = paid, original_unit_price = regular, nullable)

InventoryMovement ──> ProductVariant       (+ movement_type, reference_type, reference_id)

ChartOfAccount self-FK parent
ChartOfAccount ──> AccountingTransaction   (opening_transaction)
AccountingTransaction 1──* AccountingTransactionLine ──> ChartOfAccount

Review   ──> Product   (unique per created_by + product, moderated)
ProductQuestion ──> Product   (asked_by ──> User, answered_by ──> User)
Wishlist ──> Product   (owner is created_by)
Cart     ──> (owner is created_by, status ACTIVE/CHECKED_OUT/ABANDONED)
Cart  1──* CartItem ──> Product

ShippingZone 1──* ShippingZoneRule     (CITY / POSTCODE match)
ShippingZone 1──* ShippingRate ──> ShippingMethod   (base_charge, free threshold)

BlogPost  ──> User      (author, FK, nullable, SET_NULL)
BlogPost *──* Category  (the shared category tree, reused)
BlogPost *──* BlogTag
BlogPost     featured_image is an ImageField on the post itself

Campaign 1──* CampaignSelection ──> Product / Category / Brand
                                   (kind PRODUCT / CATEGORY / BRAND / EXCLUDE_PRODUCT;
                                    include_descendants for CATEGORY; a PRODUCT pick may
                                    carry an override type/value)
Campaign 1──* CampaignProduct   ──> Product   (stored list, unique per campaign + product;
                                   the override copied from its PRODUCT pick; the rule
                                   itself is read from the Campaign)
Campaign *──* Banner            (banner_api, shown only while the campaign is LIVE)
Campaign   ──> CmsPage          (cms_api, FK nullable, PROTECT: a linked page cannot be deleted)
SaleItem   ──> Campaign         (campaign, FK nullable, SET_NULL) + campaign_name (copy of the name)
```

**Note on `Brand`:** `Brand` has a full model, serializer set, ViewSet and
`/api/v1/brands/` endpoints, and `Product.brand` is a nullable `SET_NULL`
foreign key to it (sales campaigns can select products by brand).

**Note on ownership:** `Cart` and `Wishlist` have no dedicated `user` field —
ownership is expressed through `created_by` from `UserStampedModel`.

**Note on the blog:** `BlogPost` keeps `author` as a field of its own,
separate from `created_by`, because the writer credited on a post is not
always the account that saved it. Categories reuse `category_api.Category`
rather than a second tree; tags are blog-specific (`BlogTag`). There is no
generic media entity in the repository — `ProductImage` is bound to a
product by a foreign key — so the featured image is an `ImageField` on the
post, the same shape `Brand.logo` uses. `legacy_id` on both blog models
carries the identifier from the system the content was migrated from and is
never client input. `view_count` on `BlogPost` is a lifetime view counter
incremented on every post-detail read, kept for future popular-post,
-category and -tag ranking.

**Note on sales campaigns:** a campaign's stored state is `DRAFT`,
`PUBLISHED` or `CANCELLED`; whether it is scheduled, live or ended is worked
out from `start_at` / `end_at` on every request, never stored, so nothing
runs in the background. A product is in at most one published campaign whose
dates overlap, enforced in the service under a row lock (not by a database
range constraint, since the tests run on SQLite). `CampaignProduct` is the
stored result of the selection at publish or refresh time; products that are
upcoming, out of stock, or whose price the rule would not lower stay in it and
are skipped when the price is worked out. See
[business-rules.md](business-rules.md#sales-campaigns).

**Note on System Builder:** `Builder 1──* BuilderStep 1──* BuilderStepCategory
*──> Category` (`PROTECT` - a category in use by an active mapping cannot be
deleted). A builder also has ordered `BuilderStepGroup`s; `BuilderStep.group`
is an optional `SET_NULL` FK to a group of the same builder (issue #613).
`system_builder_api` holds no FK to `Product` anywhere; a step's
eligible products are resolved at request time from its mapped categories,
never stored. Products can carry structured attributes
(`Attribute`/`AttributeValue`, issue #615), but no builder compatibility
rule uses them yet (see
[business-rules.md](business-rules.md#system-builder)).

**Note on product attributes:** `Attribute` (e.g. "RAM Type") `1──*`
`AttributeValue` (e.g. "DDR5"); `ProductAttributeValue` links a product to a
value (unique per product + value, indexed on value + product for filtering).
Values are shared by every product that has them, so a storefront filter
lists each value once. There is no attribute-to-category mapping: a
category's filters are derived from the attributes its products carry. See
[business-rules.md](business-rules.md#product-attributes).

**Note on scan targets:** `ContentScan` does not use a foreign key to the
object it scanned. It records `content_type` (a `ScanContentType` choice)
plus `object_id`, the same loose-reference pattern
`InventoryMovement.reference_type` / `reference_id` already uses. This keeps
the scanner decoupled from `Product` and `Category` and lets new content
types be added without a schema change. `ContentScanFinding` references its
rule the same way, with `detector` plus `rule_id_value`, because the seven
rule types are separate models.

## Key enumerations

| Enum | Location | Values |
|---|---|---|
| `User.ROLE_CHOICES` | `user_api/models/user.py` | `OWNER`, `STAFF`, `CUSTOMER` |
| `CustomerProfile.CUSTOMER_TYPE_CHOICES` | `customer_api/models.py` | `POS`, `FACEBOOK`, `WEBSITE` |
| `CampaignStatus` | `sms_api/constants.py` | `DRAFT`, `SCHEDULED`, `SENDING`, `COMPLETED`, `CANCELLED` (audience: `ALL`, `SELECTED`, `NONE` = imported lists only; recipients: `PENDING`, `DISPATCHED`, `SKIPPED`, `CANCELLED`) |
| `SmsMarketingChangedBy` | `customer_api/models/customer.py` | `CUSTOMER`, `STAFF` (who last changed the promotional SMS opt-out) |
| `AccountType` | `account_api/models/chart_of_account.py` | asset / liability / equity / income / expense family |
| `TransactionStatus`, `TransactionType` | `transaction_api/models/transaction.py` | draft/posted; transaction classification |
| `PurchaseStatus` | `purchase_api/models/purchase.py` | `DRAFT`, `CONFIRMED`, `CANCELLED` |
| `SaleStatus` | `sale_api/models/sale.py` | with `get_next_sale_statuses()` transition helper |
| `MovementType` | `inventory_api/models/inventory.py` | `PURCHASE`, `SALE`, `REFUND`, `ADJUSTMENT`, `OPENING` |
| `ReferenceType` | `inventory_api/models/inventory.py` | `PURCHASE`, `ORDER`, `RETURN`, `MANUAL` |
| `PaymentType` | `supplier_api/models/supplier.py` | supplier payment terms |
| `ModerationStatus` | `EcommerceBackend/core/choices.py` | `PENDING`, `APPROVED`, `REJECTED` |
| `CartStatus` | `EcommerceBackend/core/choices.py` | `ACTIVE`, `CHECKED_OUT`, `ABANDONED` |
| `ScanContentType` | `content_security_api/models/choices.py` | `PRODUCT`, `CATEGORY` |
| `DetectorType` | `content_security_api/models/choices.py` | `KEYWORD`, `DOMAIN`, `HTML_TAG`, `HTML_ATTRIBUTE`, `REDIRECT`, `HIDDEN_CONTENT`, `OBFUSCATION` |
| `RuleCategory` | `content_security_api/models/choices.py` | `GAMBLING`, `ADULT`, `DRUG`, `MALWARE`, `SCAM`, `SPAM`, `PHISHING`, `REDIRECT`, `INJECTION`, `OBFUSCATION`, `HIDDEN_CONTENT` |
| `RuleSeverity` | `content_security_api/models/choices.py` | `INFO`, `LOW`, `MEDIUM`, `HIGH`, `CRITICAL` |
| `ScanStatus` | `content_security_api/models/choices.py` | `CLEAN`, `LOW_RISK`, `REVIEW`, `HIGH_RISK`, `CRITICAL` |
| `FindingReviewStatus` | `content_security_api/models/choices.py` | `PENDING`, `FALSE_POSITIVE`, `CONFIRMED`, `RESOLVED` |
| `RequestOutcome` | `request_log_api/models/choices.py` | `SUCCESS`, `CLIENT_ERROR`, `SERVER_ERROR`, `EXCEPTION` |
| `ClientType` | `request_log_api/models/choices.py` | `WEB`, `MOBILE`, `ADMIN`, `EXTERNAL`, `UNKNOWN` |
| `DeviceType` | `request_log_api/models/choices.py` | `DESKTOP`, `MOBILE`, `TABLET`, `BOT`, `UNKNOWN` |
| `BlogPostStatus` | `blog_api/models/choices.py` | `DRAFT`, `PUBLISHED` |
| `ProductQuestionStatus` | `product_question_api/models/product_question.py` | `PENDING`, `PUBLISHED`, `HIDDEN` |
| `ProductQuestionSource` | `product_question_api/models/product_question.py` | `CUSTOMER`, `STAFF` |
| `SmsStatus` | `sms_api/constants.py` | `PENDING`, `PROCESSING`, `SENT` (accepted by the gateway), `FAILED` |
| `SmsType` | `sms_api/constants.py` | `TEST`, `PHONE_VERIFICATION`, `WELCOME` |
| `SenderType` | `sms_api/constants.py` | `MASKED`, `NON_MASKED` (on `SmsCampaign` and `SmsLog`) |
| `SalesCampaignState` | `campaign_api/constants.py` | stored: `DRAFT`, `PUBLISHED`, `CANCELLED` (not the SMS `CampaignStatus`) |
| `SalesCampaignPhase` | `campaign_api/constants.py` | computed, never stored: `DRAFT`, `SCHEDULED`, `LIVE`, `ENDED`, `CANCELLED` |
| `CampaignSelectionKind` | `campaign_api/constants.py` | `PRODUCT`, `CATEGORY`, `BRAND`, `EXCLUDE_PRODUCT` |
| `CampaignSkipReason` | `campaign_api/constants.py` | `UPCOMING`, `OUT_OF_STOCK`, `AMOUNT_NOT_BELOW_PRICE`, `IN_OTHER_CAMPAIGN` (reported by the preview) |

Enums surfaced in the OpenAPI schema are named via `ENUM_NAME_OVERRIDES` in
`EcommerceBackend/settings.py`. Add an entry there when introducing a new
choice set that appears in more than one serializer.

## Custom model permissions

Declared in `Meta.permissions` and shipped with a migration:

- `user_api.User` — `change_user_email`, `change_user_username`,
  `change_user_password`, `assign_user_role`, `remove_user_role`
- `category_api.Category` — `mark_category_as_menu`,
  `remove_category_from_menu`
- `content_security_api.ContentScan` — `run_content_scan`
- `content_security_api.ContentScanFinding` —
  `review_content_scan_finding`, `resolve_content_scan_finding`
- `request_log_api.RequestLog` — `view_request_log_request_payload`,
  `view_request_log_response_payload`, `view_request_log_error_details`,
  `view_request_log_traceback`
- `blog_api.BlogPost` — `publish_blog_post`, `unpublish_blog_post`
- `review_api.Review` — `approve_review`, `reject_review`
- `sms_api.SmsLog` — `send_test_sms`, `check_sms_delivery`
- `cms_api.CmsSection` — `publish_cms_section`,
  `unpublish_cms_section`, `archive_cms_section`
- `cms_api.CmsPage` — `publish_cms_page`, `unpublish_cms_page`,
  `archive_cms_page`
- `campaign_api.Campaign` — `publish_campaign`, `cancel_campaign`
  (issue #959)

See [business-rules.md](business-rules.md#custom-model-permissions) for how
they are applied.
