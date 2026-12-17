# AGENTS.md

Primary entry point for coding agents. Read this before starting any task.

## Project identity

Reusable, business-agnostic Django + Django REST Framework e-commerce backend.
One codebase serves several storefronts (Zayrah Life, Best Computer Hub,
bikkhato). Deployments differ by configuration, never by code.

**Do not introduce store-specific logic.**

## Stack

Django 5.2.20 · DRF 3.16.1 · SimpleJWT · drf-spectacular · django-filter ·
PostgreSQL · gunicorn. Full list in `requirements.txt`.

## Architecture at a glance

- 18 domain apps, all named `*_api`, registered in `LOCAL_APPS`
  (`EcommerceBackend/settings.py`).
- Shared components live in `EcommerceBackend/core/`
  (`models.py`, `pagination.py`, `permission.py`, `choices.py`,
  `exceptions.py`). Reuse them before writing new ones.
- Routing: `EcommerceBackend/urls.py` → `api/` →
  `EcommerceBackend/all_urls.py` → each app's `urls/__init__.py` → `urls/v1.py`.
  Every endpoint is served under **`/api/v1/`**.
- Settings read from `EcommerceBackend/env.py`, which is gitignored and
  created from `.env.example`.

Details: [docs/architecture.md](docs/architecture.md) ·
[docs/domain-model.md](docs/domain-model.md)

## Standard app layout

```text
<name>_api/
├── models/          # package; customer_api and meta_api use a flat models.py
├── serializers/
├── services.py      # or services/ package — see docs/conventions.md
├── views/v1/
├── urls/            # __init__.py mounts v1/, v1.py registers the router
├── migrations/
├── filters.py       # only where a FilterSet class is needed
├── admin.py
├── apps.py
└── tests.py
```

## Repository rules

- **Never edit an applied migration.** Create a new one and review it before
  committing.
- **flake8 is the source of truth for linting.** Run `flake8` (or
  `flake8 path/to/file.py`) before finishing; the repo is currently clean and
  CI blocks on it. Do not add `# noqa` without a reason.
- Search before creating. Before adding a model, serializer, view, service,
  filter, permission or utility, look for an existing one and prefer
  extending it.
- Avoid N+1 queries — use `select_related()` / `prefetch_related()` /
  `Prefetch`.
- Do not commit `EcommerceBackend/env.py`, `media/`, or secrets.
- Branches are named `<issue-number>-<kebab-slug>`; commits read
  `done:` / `fixed:` / `updt:` + `issue#NNN - description`; PRs target `dev`.

## Task workflow

**Mandatory for every task** (approved 2026-12-05). Each task given to an
agent runs end to end through GitHub:

1. **Issue** — create a GitHub issue in this repository first
   (`gh issue create`): problem or goal, cause if known, scope. Use an
   existing label (`bug`, `enhancement`, `improvement`, `documentation`, …).
2. **Branch** — branch from an up-to-date `dev`:
   `<issue-number>-<kebab-slug>`.
3. **Commit step by step** — one logical step per commit (e.g. code, then
   tests, then docs), each in the repository's message format
   (`done:` / `fixed:` / `updt:` + `issue#NNN - description`).
4. **Pull request** — when the work is complete and checked (`flake8`,
   relevant tests), push the branch and open a PR into `dev` with
   `Closes #NNN`, a summary and a test plan.

Rules:

- **Self-contained.** Issues, commits and PRs describe only this
  repository's work. Do not reference or link another repository's issues
  or pull requests.
- **No mentions.** Never `@mention` people in issues, commits or PRs.
- **No change, no issue.** If a task needs no change in this repository,
  do not open an issue, branch or PR here; say so in the summary instead.
- Never merge the PR yourself.

## Agent behaviour rules

These are approved project rules, not suggestions.

1. **Inspect before modifying.** Read the file you are changing *and* the
   equivalent file in a neighbouring app before writing code. Conventions in
   this repo are not uniform — match the local pattern.
2. **Ask when a business rule is ambiguous.** Especially for accounting,
   inventory, pricing and permissions. Do not infer a rule from a single
   example. See [docs/business-rules.md](docs/business-rules.md).
3. **Report pre-existing breakage; do not fix it unasked.** If you find a
   broken import, failing test or dead module unrelated to your task, name it
   in your summary and leave it alone.
4. **Conventions marked "Preferred direction" in
   [docs/conventions.md](docs/conventions.md) apply to new code only.** Do not
   retrofit existing apps to them.

## Implementation workflow

**Mandatory for new features** (approved 2026-08-23). Existing apps are
grandfathered and are not retrofitted.

```text
Models → Services → Serializers → APIs/ViewSets → Permissions → Admin → Tests
```

1. **Models** — inherit the relevant abstract bases from
   `EcommerceBackend/core/models.py`; add indexes, constraints and
   `related_name`; generate the migration.
2. **Services** — put the domain operation in the app's service module, wrap
   state changes in `transaction.atomic`, raise
   `rest_framework.exceptions.ValidationError` for rule violations.
3. **Serializers** — separate list / detail / write serializers; field-level
   and cross-field input validation lives here.
4. **APIs/ViewSets** — keep thin; select the serializer in
   `get_serializer_class()` on `self.action`; register in `urls/v1.py`; tag
   with `@extend_schema(tags=[...])`.
5. **Permissions** — see [docs/conventions.md](docs/conventions.md#permissions).
6. **Admin** — register with `@admin.register(Model)`.
7. **Tests** — see below.

## Coding conventions

Short version: 4-space indent, ≤79 columns (flake8 default), absolute imports,
stdlib → Django → third-party → `EcommerceBackend.core` → local app. No type
annotations are used in the codebase today.

Everything else — models, services, serializers, views, permissions, soft
delete, filtering, naming, migrations, OpenAPI — is in
[docs/conventions.md](docs/conventions.md). Read the relevant section before
implementing.

## Testing expectations

Tests are **best effort**, not a hard gate (approved 2026-08-23). Add tests
where the change warrants them; prefer API tests through `/api/v1/`.

Current state, for accuracy: 84 tests exist, 7 of 15 apps have placeholder
`tests.py`, `origin_api` has none, 22 currently fail, and CI does not run
them. Do not treat a failing suite as evidence your change broke something —
check [docs/testing.md](docs/testing.md) first.

## Commands

```bash
source env/bin/activate

python manage.py migrate
python manage.py runserver
python manage.py test --settings=EcommerceBackend.test_settings
python manage.py test <app> --settings=EcommerceBackend.test_settings
python manage.py makemigrations <app>
flake8
```

Swagger UI at `/docs/`, ReDoc at `/redoc/`, raw schema at `/schema/`.

## Documentation maintenance

Documentation is part of development:

1. Update [docs/project-structure.md](docs/project-structure.md) when files or
   folders are created, deleted, renamed or moved.
2. Update [docs/architecture.md](docs/architecture.md) if architecture changes.
3. Update [docs/business-rules.md](docs/business-rules.md) if business rules
   change.
4. Update [docs/domain-model.md](docs/domain-model.md) if models or their
   relationships change.

## Completion checklist

- [ ] Code implemented, matching the neighbouring app's pattern
- [ ] Migrations created and reviewed (never edited in place)
- [ ] URLs registered under `urls/v1.py`
- [ ] `@extend_schema(tags=[...])` applied
- [ ] Admin updated if needed
- [ ] Tests added where warranted
- [ ] `flake8` clean
- [ ] Documentation updated (see above)
- [ ] Pre-existing problems found along the way reported, not silently fixed
- [ ] Issue created, work committed step by step, PR opened into `dev` (see [Task workflow](#task-workflow))

## Decisions log

Approved project decisions. Append new entries here.

| Date | Decision |
|---|---|
| 2026-08-23 | Models → Services → Serializers → APIs/ViewSets → Permissions → Admin → Tests is mandatory for new features; existing apps are grandfathered. |
| 2026-08-23 | Where the repo is inconsistent, docs describe all existing patterns and mark a preferred direction for new code only. |
| 2026-08-23 | Preferred soft delete for new code: `SoftDeleteModel.soft_delete()`. |
| 2026-08-23 | Preferred permissions for new endpoints: `PublicReadPermissionMixin` for storefront-readable resources, `IsAuthenticated` otherwise, `CustomPermissionAccessMixin` for actions needing a dedicated permission. |
| 2026-08-23 | Testing is best effort; no hard coverage gate. |
| 2026-08-23 | Agents report pre-existing breakage rather than fixing it unasked. |
| 2026-08-25 | Content Security Scanner lives in `content_security_api`, a cross-cutting app that reads other apps' content through `services/content_sources.py` only and never writes to them. |
| 2026-08-25 | Scanner severity weights (INFO 0 / LOW 10 / MEDIUM 25 / HIGH 50 / CRITICAL 80), capped-sum risk score and status thresholds (0 CLEAN, 1-24 LOW_RISK, 25-49 REVIEW, 50-79 HIGH_RISK, 80-100 CRITICAL) approved. See [docs/business-rules.md](docs/business-rules.md#content-security). |
| 2026-08-25 | The scanner ships no keyword or domain rules. Only deterministic technical rules are seeded; suspicious keyword and domain lists are entered by authorised users. |
| 2026-08-25 | Detection rules take no user-supplied regular expression; matching modes are fixed (`WORD`/`SUBSTRING`, `EXACT`/`SUBDOMAIN`) and rules are global, not content-type scoped. |
| 2026-08-25 | Finding review is `PENDING -> FALSE_POSITIVE` or `PENDING -> CONFIRMED -> RESOLVED`; review never changes a scan's risk score or status, and a re-scan carries review state forward for identical findings. |
| 2026-08-25 | The scanner detects and reports only. It never modifies, sanitises, unpublishes or deactivates scanned content, and makes no external network request. |
| 2026-08-30 | `POST /api/v1/content-security/scans/` takes a `scan_type` of `OBJECT` (default), `CONTENT_TYPE` or `ALL`. The backend owns the list of supported content types; an `ALL` request does not send it. A bulk run returns its counters with an empty `scans`. See [docs/business-rules.md](docs/business-rules.md#what-one-scan-run-covers). |
| 2026-08-30 | API request logging lives in `request_log_api`, a cross-cutting app whose `RequestLogMiddleware` writes one immutable `RequestLog` per HTTP request. It is an observability layer: no business logic reads it, and a logging failure never affects an API response. |
| 2026-08-30 | Request logging and entity/database audit logging stay separate systems, correlated later through `request_id` if needed. |
| 2026-08-30 | Sensitive-data sanitization is centralised in `request_log_api/services/sanitizer.py` and applied recursively to every payload before persistence. Endpoints never declare what is sensitive. Uploaded file contents are never stored. |
| 2026-08-30 | Request log storage goes through the `RequestLogStorage` abstraction, backed by PostgreSQL today and selected by `REQUEST_LOG_STORAGE`. No queue, worker, ClickHouse or external service is introduced. |
| 2026-08-30 | Phases 1-7 of [docs/api-request-logging-plan.md](docs/api-request-logging-plan.md) are implemented. Exporting (phase 8), IP/bot enrichment (phase 9) and the analytics storage migration (phase 10) remain future scope, as does the geolocation column set. |
| 2026-09-07 | Editorial content lives in `blog_api` (`BlogPost`, `BlogTag`). It reuses `user_api.User` for the author and `category_api.Category` for categories; there is no `BlogAuthor`, no `BlogCategory` and no second category tree. |
| 2026-09-07 | A blog post is always created as a draft. `status` and `published_at` are not writable through the CRUD serializers; publishing is `POST /api/v1/blog/posts/{id}/publish/` and `.../unpublish/`, each behind its own model permission (`publish_blog_post`, `unpublish_blog_post`), so create never implies publish. See [docs/business-rules.md](docs/business-rules.md#blog). |
| 2026-09-07 | Blog SEO metadata stays on `BlogPost` (`seo_title`, `seo_description`, `seo_focus_keyword`, `seo_noindex`, `seo_nofollow`) — no separate SEO model, and no WordPress/Rank Math internals. The featured image is an `ImageField` on the post; the repository has no generic media entity to reuse (`ProductImage` is bound to a product). |
| 2026-10-13 | A PENDING storefront order whose stock reservation expires is cancelled automatically (stock released, customer emailed) by the `expire-pending-orders` Celery Beat task. See [docs/business-rules.md](docs/business-rules.md#storefront-orders). |
| 2026-10-13 | Celery worker and Beat are managed on the servers and documented in [docs/deployment.md](docs/deployment.md); the GitHub deploy workflows are not changed to restart them until the unit names exist on every server. |
| 2026-10-25 | The delivery area a customer picks at checkout is stored on the address (`CustomerAddress.shipping_zone`, nullable FK to `ShippingZone`). Zone resolution for shipping options and checkout is address zone → postcode rule → city rule → default zone; the existing rule matching stays as the fallback. Customers read zones from `GET /api/v1/shipping/zones/available/`. See [docs/checkout-api.md](docs/checkout-api.md#0-delivery-area-and-shipping-address). |
| 2026-10-25 | Storefront orders no longer require pre-existing variants or stock. A product with no active variant gets a default variant (`P-<product id>`) created at checkout; a variant with no inventory movements is *untracked* and is sold without reservation, expiry or deduction until opening stock is recorded. `SaleItem`, reservations and the ledger keep their non-null variant key. See [docs/business-rules.md](docs/business-rules.md#storefront-orders). |
| 2026-11-01 | Internal order notifications: every sale creation (all channels) and every customer or staff cancellation emails each active `OrderNotificationRecipient` (one email per recipient). Recipients are managed through the admin API behind Django model permissions, not env or code. See [docs/business-rules.md](docs/business-rules.md#order-notifications). |
| 2026-11-07 | CMS Phase 1 (`cms_api.CmsSection`): section-type schemas are code-owned per type name; `GET /api/v1/cms/section-types/` is `IsAuthenticated`; archive is archive-only (no unarchive) per spec. Wagtail's internal publish checks use auto-generated codenames, so CMS services call Wagtail actions with `skip_permission_checks=True` and enforce spec permissions (`publish_cms_section`, `unpublish_cms_section`, `archive_cms_section`) in DRF. Rollback = restore old revision content + publish as a new revision. See [docs/cms-architecture.md](docs/cms-architecture.md#phase-1-verification-results-2026-11-07). |
| 2026-11-09 | CMS Phase 3 (scheduling, redirects, preview, sitemap): `go_live_at`/`expire_at` are accepted only on the publish actions, never on create/update, so scheduling an unpublish still requires `unpublish_cms_page`/`unpublish_cms_section`. The `cms-publish-scheduled` Beat task wraps Wagtail's own `publish_scheduled` command (no sweep logic reimplemented) and adds slug-change redirect creation. `publish_page`/`unpublish_page` were switched from the generic `PublishRevisionAction`/`UnpublishAction` to the Page-specific `PublishPageRevisionAction`/`UnpublishPageAction` so `page_published`/`page_unpublished` fire from every path that can make a page live, not only some of them. Wagtail's own slug-change auto-redirect (`WAGTAILREDIRECTS_AUTO_CREATE`) is disabled, since left on it creates a redirect on a draft-only slug edit. Redirect history (`GET /api/v1/cms/redirects/`) is gated on `view_cmspage`, not a new codename. Preview tokens extend to sections as well as pages. See [docs/cms-architecture.md](docs/cms-architecture.md#phase-3-verification-results-2026-11-09). |
| 2026-11-09 | CMS Phase 4A (navigation): `CmsNavigationMenu`/`CmsNavigationItem` are plain Django models (no Wagtail revisions); one permission, `manage_cms_navigation`, gates every menu and item operation rather than the usual add/view/change/delete split. `is_active` (`SoftDeleteModel`) is the only "enabled" flag — the write serializers never expose it, so `DELETE` (→ `soft_delete()`) is the one path that deactivates a menu, with no restore action. A `CmsPage` referenced by a navigation item can never be deleted (`PROTECT` FK): `delete_page`'s guard now lists it in the structured `dependencies` response instead of raising a raw `ProtectedError`, and unlike child pages/`ReferenceIndex` references, this one is never acknowledgeable. The public menu-tree read (`GET /api/v1/cms/public/navigation/{key}/`) prunes an invisible item's whole subtree and omits a `PAGE` item whose target isn't live/is archived; it is not cached (Phase 5). See [docs/cms-architecture.md](docs/cms-architecture.md#phase-4a-verification-results-2026-11-09). |
| 2026-11-09 | CMS Phase 4B (media): `CmsMediaConfig` is a singleton (fixed-pk `save()` + a database `CheckConstraint`, read only via `get_solo()`) controlling upload limits for Wagtail's stock `Image`/`Document` models — no custom Image/Document model. Wagtail's own size/extension/pixel checks live only in its admin form fields, never in `full_clean()` or a DRF serializer, so `cms_api/services/media.py` reimplements them against `CmsMediaConfig`, never `WAGTAILIMAGES_*`/`WAGTAILDOCS_*` settings. Images are validated with a real Pillow decode (adapting `product_api`'s existing pattern) plus a format-vs-extension check, never trusting the browser's `content_type`. `alt_text` is `Image.description`, exposed under a different name, not a new field. Media is two resources (`/media/images/`, `/media/documents/`) plus a `/media-config/` singleton endpoint, all gated on one permission, `manage_cms_media`; deletion is `ReferenceIndex`-guarded with no `acknowledge` override, matching `delete_section`. See [docs/cms-architecture.md](docs/cms-architecture.md#phase-4b-verification-results-2026-11-09). |
| 2026-11-09 | CMS Phase 4C (audit log): `GET /api/v1/cms/audit-logs/` reuses Wagtail's own `PageLogEntry`/`ModelLogEntry` tables (no new storage), gated on `view_cmspage` (same reuse as `GET /redirects/`), restricted to an explicit CMS-owned content-type allowlist so unrelated snippet activity (`Product`/`Category`/`Brand`) never leaks in. The two log tables can't be combined in one query (`PageLogEntry.object_id` is a Python property, not a column), so each is filtered by the date window and merged in Python; the window defaults to 90 days and a wider explicit range is clamped to 365, never rejected, so the full history is never loaded. This phase also closed three pre-existing audit gaps found by its own audit: page archive/restore logged nothing; page deletion attributed the actor as "system" (`page.delete()` was missing `user=user`, which in turn required `skip_permission_checks=True` once added, since passing `user` turns on Wagtail's own unrelated delete-permission check); and page/section rollback was indistinguishable from an ordinary publish (now `cms_api.rollback`). Navigation and media writes, which previously logged nothing at all, now log every create/update/delete (one entry per reorder call, not per item moved). See [docs/cms-architecture.md](docs/cms-architecture.md#phase-4c-verification-results-2026-11-09). |
| 2026-11-12 | CMS Phase 5B (Wagtail Admin business rules): the admin enforces the same rules as the DRF CMS API — reserved paths are blocked in `CmsPageForm.clean_slug` and re-vetoed by a `before_publish_page` hook (covers bulk publish/workflow/moves that skip the form); a page or subtree referenced by navigation items cannot be deleted from the admin (`before_delete_page` hook, never a raw `ProtectedError` — closes a pre-existing hole where descendant nav references 500'd on the DRF path too, fixed via the shared `nav_item_dependencies`); admin slug-change publishes create slug-change redirects exactly once through a `pre_save`/`page_published` signal pair with a thread-local `suppress_signal_redirects()` around the DRF/sweep explicit creation paths (which keep their explicit acting user; signal-created redirects log with the LogContext fallback user); section delete through the admin goes through `delete_section` (ReferenceIndex guard, soft delete, acting-user log). See [docs/cms-architecture.md](docs/cms-architecture.md#phase-5b-verification-results-2026-11-12). |
| 2026-11-12 | CMS Phase 5C (caching, `cms_api/services/cache.py`): public page/sitemap/navigation/section-type responses are cached on the `"cms"` Redis alias with registry-key invalidation (no `delete_pattern()`, matching `category_api/services/cache.py`), driven by Wagtail's `published`/`unpublished` signals (`sender=CmsSection`), the Page-specific `page_published`/`page_unpublished`/`post_page_move` (`sender=CmsPage`), and explicit `transaction.on_commit` calls in `services/pages.py`/`cms_section.py`/`navigation.py` for the archive/restore/delete/nav-write operations no Wagtail signal covers. Caching is keyed by page id, never by path or `(page_id, revision_id)` as originally specced, since a descendant's rendered path depends on its ancestors' published slugs. A global section's referencing pages are found via `ReferenceIndex`, filtered to `isinstance(source, Page)` (the index groups by an instance of the base `Page` model, not `CmsPage` — an initial `source is CmsPage` filter silently matched nothing, caught by the new tests, not by inspection). Known, TTL-bounded gap: `ReferenceIndex` reflects a page's current/draft composition, not its published revision, so a page whose live revision still embeds a section that an unpublished draft has since dropped can be missed by that fan-out. `test_settings.py`'s `"cms"` alias defaults to `DummyCache` (cache-behaviour tests opt into `LocMemCache` via `override_settings`). See [docs/cms-architecture.md](docs/cms-architecture.md#phase-5c-verification-results-2026-11-12). |
| 2026-11-12 | Phase 5C cache consistency follow-up (closes the 5C known gap above): a global section change now drops **every** cached page detail (`invalidate_all_page_details`) instead of fanning out through `ReferenceIndex` — the index tracks draft composition while published output embeds the section through the page's published revision, so a page whose unpublished draft dropped the section was missed. The cache registry is removed entirely (every group was always one deterministic key): payloads are read/written/deleted under their literal key alone, so concurrent workers cannot strand a key past later invalidation; cross-process invalidation holds on Redis, `LocMemCache` stays per-process (backend property), the residual cache-aside write race is TTL-bounded. Concurrency tests use real threads plus a slow-delete cache proxy, since plain in-process threads cannot reproduce a cross-worker interleaving. See [docs/cms-architecture.md](docs/cms-architecture.md#phase-5c-cache-consistency-fixes-2026-11-12). |
| 2026-11-12 | CMS Phase 5C cache-consistency hardening (closes the cache-aside race left TTL-bounded above): every CMS payload is now generation-keyed (`cms:<base>:<generation>`; counter under `cms:gen:<base>`) — a reader captures its generation *before* the database read and writes only under it, while `transaction.on_commit` invalidation advances the counter (`incr`) only after successful commits, so a stale in-flight write lands under a dead generation and can never repopulate the active namespace. Counters use atomic `add`/`incr` (Redis `SETNX`/Lua `INCRBY`, `LocMemCache` lock), never expire, and seed from `time.time_ns()` so a dropped counter cannot resurrect an older era. Global-section invalidation verified complete: only the detail payload embeds section content, and a section change advances every page-detail generation; page list, sitemap and navigation stay out of section fan-out by design (verified against the serializers and `resolve_navigation_tree`). See [docs/cms-architecture.md](docs/cms-architecture.md#phase-5c-cache-consistency-hardening-2026-11-12). |
| 2026-11-24 | Hourly database backup: `EcommerceBackend.tasks.dump_database_task` (Beat `dump-database-hourly`) runs `pg_dump` every hour into root `db_backup/` (gitignored, plain SQL); `cleanup_old_db_backups_task` (Beat `cleanup-old-db-backups`, daily) deletes dumps older than 7 days. Dump and restore commands are documented as comments in `EcommerceBackend/tasks.py`. `pg_dump` must be on the server PATH. |
| 2026-11-27 | Order tracking is public: `GET /api/v1/sales/track/{invoice_number}/` (`SaleViewSet.track`, `AllowAny`) returns a whitelist of order data (items, totals, status, shipping method snapshot) and never customer identity, `shipping_address_snapshot`, `notes`, payment information or idempotency fields. Unknown and inactive invoices both return 404. Guessable invoice numbers are an accepted risk; no throttling. See [docs/business-rules.md](docs/business-rules.md#order-tracking). |
| 2026-12-03 | System Builder, iteration 1 (`system_builder_api`, issue #604): both PC Builder and CC Builder are in scope, built as a config/navigation layer only — `Builder` → `BuilderStep` → `BuilderStepCategory` (mapping onto existing `category_api` categories, with `include_descendants`). No cart integration, no bulk/atomic add-to-cart, no guest-cart work and no compatibility/build-validation engine in this iteration: the frontend resolves product id + quantity per step itself and adds to the existing, unmodified cart API directly. A step's eligible-product list additionally requires a positive price and at most one active variant, mirroring checkout's own `_resolve_variant()` ceiling, so nothing listed is a dead-end product page. Builders are seeded via admin/API, never a data migration (this is a shared, multi-storefront codebase). `category_api.delete_category()` was extended to also block deleting a category still mapped to an active builder step. Structured per-product compatibility attributes (CPU socket, PSU wattage, etc.) do not exist yet (`Product.specifications` is free text) and are deferred to a later issue, as is any compatibility rule engine. See [docs/business-rules.md](docs/business-rules.md#system-builder). |
| 2026-12-05 | `POST /api/v1/system-builder/builder-step-categories/` (issue #604 follow-up) accepts `categories` (a list of category ids, sharing one `builder_step`/`include_descendants`) as an alternative to the single-mapping `category`, so the admin can attach several categories to a step in one request; exactly one of the two must be given, a `categories` request rejects the whole batch (no partial creation) on a duplicate id or an already-mapped category, and it does not accept `display_order` — mappings are appended in the submitted order and reordered afterwards via the existing `reorder` action. The response is a single object for `category`, a JSON array for `categories`. The frontend's `/admin/system-builder/step-categories` create form was updated to a multi-select to match. See [docs/business-rules.md](docs/business-rules.md#system-builder). |
| 2026-12-05 | Builder and builder-step slugs are always lowercase (issue #607): the create/update serializers lowercase any submitted slug via `EcommerceBackend.core.serializers.fields.LowercaseSlugField` instead of rejecting uppercase, and a case-variant of an existing slug is a duplicate (400). Existing rows are not migrated; lookups stay exact. See [docs/business-rules.md](docs/business-rules.md#system-builder). |
| 2026-12-05 | Every task follows the [Task workflow](#task-workflow): GitHub issue → `<issue-number>-<kebab-slug>` branch from `dev` → step-by-step commits → PR into `dev` closing the issue. Issues, commits and PRs are self-contained to this repository (no links to another repository's issues/PRs) and never `@mention` people. A task needing no change here gets no issue or PR here. |
| 2026-12-06 | System Builder steps can be grouped (issue #613): `BuilderStepGroup` (per builder, `name`, `display_order`, soft delete; name unique per builder case-insensitively) and an optional same-builder `BuilderStep.group` (`SET_NULL`). Deleting a group ungroups its steps rather than blocking or deleting them. Admin CRUD at `/api/v1/system-builder/builder-step-groups/`; the storefront reads `GET /api/v1/system-builder/builders/{slug}/step-groups/` (public). See [docs/business-rules.md](docs/business-rules.md#system-builder). |
| 2026-12-08 | Structured product attributes (issue #615) live in `product_api`: `Attribute` → `AttributeValue` (shared, unique per attribute by a case/space/hyphen/underscore-insensitive key) → `ProductAttributeValue` (product link). There is no attribute-to-category model: a category's filters are derived from its products. The list filter is `attr_<attribute-slug>=<value-slug>,…` (OR within an attribute, AND across); `GET /api/v1/products/attribute-facets/` returns disjunctive counts for the same query scope as the list. Attribute and value slugs never change after create. Deleting a value or attribute is blocked while an active product uses it. Converting existing `short_description`/`specifications` text into attributes is out of scope. See [docs/business-rules.md](docs/business-rules.md#product-attributes). |
| 2026-12-08 | Legacy `short_description` bullets are imported into attributes by the `import_short_description_attributes` command (issue #617): additive and idempotent, never edits `short_description`, creates attributes as specification-only (`is_filterable=False`), skips keys that duplicate product fields or are commerce data (`Model`, `MPN`, `Brand`, `SKU`, price, stock), and keeps values as written (no splitting of compound values). See [docs/business-rules.md](docs/business-rules.md#importing-from-short_description). |
| 2026-12-09 | Only a user who has ordered a product may review it (issue #622): a qualifying order is an active `Sale` of the user's customer profile, from any channel, in any status except `CANCELLED`/`RETURNED`, containing a variant of the product. No Owner/Staff bypass. Such reviews are stored as verified purchases; reviews from before the rule are not changed. `GET /api/v1/products/{id}/review-eligibility/` (authenticated) returns `{can_review, reason}` (`ALREADY_REVIEWED`/`NOT_PURCHASED`/`null`) for the storefront. See [docs/business-rules.md](docs/business-rules.md#product-reviews). |
| 2026-12-09 | Review moderation for the admin panel (issue #624): approve and reject require the new `review_api.approve_review` / `reject_review` model permissions (one does not grant the other); `GET /api/v1/reviews/` and `/{id}/` now require `view_review` (they returned every status publicly; the storefront keeps the public `/products/{id}/reviews/`). The admin list carries product, reviewer contact details and approval fields, and excludes soft-deleted reviews. A rejected review cannot be approved over the customer's newer active review. No admin delete. See [docs/business-rules.md](docs/business-rules.md#product-reviews). |
| 2026-12-09 | Closed a missing-authorization hole (issue #626): `SaleViewSet`, `ProductViewSet`'s write actions, `ProductVariantViewSet`, `SupplierViewSet`, `ChartOfAccountViewSet`, `InventoryMovementViewSet` and the `ShippingZone`/`ShippingMethod`/`ShippingRate` ViewSets fell back to plain `IsAuthenticated`, which a self-registered CUSTOMER satisfies — letting any customer read and modify every order, and write catalog, supplier, accounting, inventory and shipping records. They now require Django model permissions through `ModelPermissionAccess`, same as the already-correct `UserViewSet`/blog/CMS/System Builder pattern; customer-facing actions mixed into the same ViewSet (`ProductViewSet` list/retrieve/review sub-resources, `ShippingZoneViewSet.available`) were left exactly as they were. `ReviewViewSet.destroy`/`update`/`partial_update` were removed outright rather than gated, since nothing called them and they contradicted the already-documented "no delete action" rule from #624. No frontend change: the Nuxt admin route guards were never the security boundary. See [docs/business-rules.md](docs/business-rules.md#permissions). |
| 2026-12-09 | Product questions and answers (issue #628) live in the new `product_question_api` (`ProductQuestion`, one product each). Anyone can ask through `POST /api/v1/products/{id}/questions/`, but only staff answer. A guest gives a name plus an email or a phone (at least one; the phone is normalised and must be 7-15 digits). The question is linked to the account with that email, else the customer profile with that phone, else to a new password-less `CUSTOMER` user with a `WEBSITE` profile. An existing account is never changed, and the response does not reveal whether one existed. A phone is not a login credential: a phone-only guest account is contact-only, and phone/OTP login is out of scope. A guest claims an email account through "forgot password"; signup with that email still refuses, and its message now points there. Questions are public only when `PUBLISHED`, which requires an answer; the signed-in asker also sees their own `PENDING` ones. Staff use standard model permissions at `/api/v1/product-questions/` (`add` creates a published staff FAQ; `change` covers edit/answer/publish/hide; `delete` is a soft delete). Asking is throttled at 5/hour per guest and 20/hour per user, with no CAPTCHA and no emails. See [docs/business-rules.md](docs/business-rules.md#product-questions). |

| 2026-12-10 | Storefront orders need a phone (issue #630). Checkout validation and order creation refuse a shipping address without a valid phone, and a shipping address created or edited through `/api/v1/customer-addresses/` must carry one (billing addresses do not). A `PATCH` that leaves the phone out stays allowed, so a legacy address can still be edited and given its phone. The format is business-agnostic and lives in `EcommerceBackend/core/phone.py`: separators removed, an optional leading `+`, 7-15 digits. Stored values and the order snapshot keep the normalised form, and storefronts may add stricter local checks. Staff-created orders (`sale_api`, all non-storefront channels) are unchanged. SMS verification of the number is deferred until the SMS gateway exists. See [docs/business-rules.md](docs/business-rules.md#storefront-orders). |
| 2026-12-10 | Issue #630 widened: a phone is **required**, not optional. Every customer address (billing too), signup (`/api/v1/auth/register/`), staff-created customers (`/api/v1/customers/`) and staff orders (`/api/v1/sales/`, refused when the customer profile has no valid phone; changing an order's customer checks the new one) need a valid phone. Serializers use the shared `EcommerceBackend.core.serializers.fields.PhoneField`. A phone can never be cleared, but a partial update that leaves it out is still accepted, so legacy rows can be edited and given a phone later; existing rows are not migrated and the DB columns stay nullable. The product-question guest rule (email **or** phone) from #628 is unchanged, and `product_question_api` now uses the shared phone helper. See [docs/business-rules.md](docs/business-rules.md#phone-numbers). |
| 2026-12-10 | Storefront orders store a billing address (issue #637): new `Sale.billing_address_snapshot` (same keys as the shipping snapshot). Checkout validate/confirm accept an optional `billing_address_id` that must be the customer's own active `BILLING` address; omitted or `null` means "same as shipping" and copies the shipping address. The idempotency fingerprint includes `billing_address_id` only when given, so existing requests keep their fingerprint. Existing and staff-created orders keep `{}`; clients show "Same as shipping address" for a storefront order with `{}`, "no billing address" for a staff order. Exposed in `GET /api/v1/sales/{id}/` and as `billing_address` in the customer order detail; never in public tracking. See [docs/business-rules.md](docs/business-rules.md#storefront-orders). |
| 2026-12-10 | SMS gateway (issue #632) lives in the new `sms_api`, built like `email_api`: one `SmsLog` per recipient, sent by a Celery task after commit that claims `PENDING -> PROCESSING`, plus a 10-minute stale-log recovery Beat task. Providers are adapters in `sms_api/providers/` selected by `SMS_PROVIDER`: `console` (logs only; the default and the test setting) and `songbird` (Songbird Telecom SMSServer, JSON `POST` so keys never sit in a URL). Settings are optional `getattr(env, ...)` values, so deployments without them keep working. Retries only where a resend cannot double-send (unreachable gateway, HTTP 5xx, Songbird `101`/`137`); a read timeout is never retried. `SENT` means accepted by the gateway; delivery reports are fetched on demand and stored raw until the provider documents their format. First iteration exposes only the staff test send (`send_test_sms`) and delivery check (`check_sms_delivery`); login and order SMS come next. See [docs/business-rules.md](docs/business-rules.md#sms). |
| 2026-12-11 | Customer summary for the admin customer details page (issue #647): a separate endpoint, `GET /api/v1/customers/{id}/summary/`, rather than extending any existing response. Over the customer's active orders on every channel: net LTV and average order value from `DELIVERED` orders only; return rate is `RETURNED` ÷ (`DELIVERED` + `RETURNED`); total orders counts every status with the cancelled count alongside; last order is the most recent of any status. Requires `customer_api.view_customerprofile` and `sale_api.view_sale`. No store credit. See [docs/business-rules.md](docs/business-rules.md#customer-summary). |
| 2026-12-11 | Staff read a customer's cart and wishlist (issue #650) through two separate read-only endpoints: `GET /api/v1/customers/{id}/cart/` (current active cart only, slim product, line totals and subtotal; viewing never creates a cart) and `GET /api/v1/customers/{id}/wishlist/` (active items, newest first, paginated). Each needs `customer_api.view_customerprofile` plus `cart_api.view_cart` or `wishlist_api.view_wishlist`. The admin customer details page has no Returns & Ledger tab: no return or ledger records exist. See [docs/business-rules.md](docs/business-rules.md#customer-cart-and-wishlist-staff). |
| 2026-12-11 | Closed a customer data leak (issue #652): any signed-in user, including a storefront customer, could list every customer at `GET /api/v1/customers/` and read the signup report. Customer profiles now follow Django model permissions for staff (`view`/`add`/`change`/`delete_customerprofile`, through `ModelPermissionAccess`), and a customer keeps view and edit access to their own profile only, since other storefronts may rely on it. This also lets staff holding `view_customerprofile` view one customer, which only superusers could do before. See [docs/business-rules.md](docs/business-rules.md#customer-profile-access). |
| 2026-12-11 | `CustomerProfile.customer_type` is fixed after creation for everyone (issue #654): it records how the customer was created and is set only on create; the update serializers no longer accept it (a superuser can still correct it in the Django admin). The staff note (`notes`) is staff-only on update: without `change_customerprofile`, a customer editing their own profile gets `CustomerProfileSelfUpdateSerializer` (name, phone, Facebook URL). Fields outside the editor's form are ignored, not rejected. See [docs/business-rules.md](docs/business-rules.md#customer-profile-access). |
| 2026-12-11 | Category slugs are unique across all categories, case-insensitively, deleted ones included (issue #657): the `unique_category_slug_ci` constraint (`Lower(slug)`) replaces `unique_slug_per_parent`, because slugs are looked up on their own (menu actions, `path`, storefront URLs) and a duplicate crashed them. Create and update lowercase a submitted slug and reject one in use; generated slugs are unique store-wide. Migration `0013` renamed existing duplicates once: the oldest category keeps the slug, later ones become `<parent-slug>-<slug>`, with `-2`, `-3`, … when there is no parent or that slug is taken. Renamed categories' old URLs are not redirected. See [docs/business-rules.md](docs/business-rules.md#category-slugs). |
| 2026-12-13 | `User.phone` (issue #669): optional, unique, one stored form set by the `USER_PHONE_PATTERN_SETTINGS` setting (default `+88` + 11 digits, `+8801712345678`), blank stored as `NULL`. Signup requires it in that form and still fills `CustomerProfile.phone` too, which is to be migrated into `User.phone` and removed later. Login by phone and keeping the two fields in sync are out of scope. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-13 | `CustomerProfile.phone` is copied onto `User.phone` by the `migrate_profile_phone_to_user` command (issue #671), not by a schema migration: dry-run first, fills only empty `User.phone`, never overwrites, reports invalid/conflicting rows for manual resolution. See [docs/business-rules.md](docs/business-rules.md#user-phone).
| 2026-12-13 | A customer can be converted into staff (issue #677): `POST /api/v1/customers/{id}/convert-to-staff/` behind the new `customer_api.convert_customer_to_staff` permission. Only `User.role` changes (`CUSTOMER` -> `STAFF`); profile, orders, phone and password are kept and no role (group) is assigned. One-way; refused for staff/owner or inactive accounts. See [docs/business-rules.md](docs/business-rules.md#converting-a-customer-to-staff). |
| 2026-12-13 | A customer's phone is read from `User.phone`, else `CustomerProfile.phone` (`CustomerProfile.account_phone`, issue #675): customer list/detail (and the order's `customer`), signup response, customer search, the `duplicate_phone` filter and the staff-order phone check. Writes to `CustomerProfile.phone` are unchanged and do not update `User.phone`. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-13 | Phone verification (issue #681): a user verifies `User.phone` with a 6-digit SMS code (`/api/v1/auth/phone-verification/{request,confirm,status}/`). Codes are stored only as a keyed hash in `sms_api.PhoneVerification`; nothing is added to `User`, a phone is verified when a verified record exists for the *current* phone. 10-minute expiry, 5 wrong attempts, resend after 2 minutes, at most 5 codes an hour. Sent only on request, never at signup. Gates nothing. SMS carrying a secret store a redacted copy (`SmsService.queue(redacted_message=...)`). See [docs/business-rules.md](docs/business-rules.md#phone-verification). |
| 2026-12-13 | Staff can read the phone verification history (issue #683): read-only `GET /api/v1/phone-verifications/` (`?user=<id>`) behind the standard `sms_api.view_phoneverification` permission, one row per code with a `VERIFIED`/`PENDING`/`EXPIRED`/`LOCKED` status; the code and its hash are never returned. The customer detail returns `user_id`. See [docs/business-rules.md](docs/business-rules.md#phone-verification). |
| 2026-12-13 | A self sign-up sends a welcome SMS (issue #692), like the welcome email: one `WELCOME` `SmsLog` to the signup phone (`sms_api/services/welcome.py`), text "Welcome to <store address>, <first name>! Your account is ready.". Only at sign-up; staff-created customers and checkout send none. A failure to queue it never fails the sign-up. See [docs/business-rules.md](docs/business-rules.md#sms). |
| 2026-12-13 | The storefront does not let a user change their email or phone (issue #694). `PATCH/PUT /api/v1/users/me/` accepts only the name and username (`UserSelfUpdateSerializer`), ignoring `email`, `phone`, `role` and `groups`; a customer's own `PATCH /api/v1/customers/{id}/` no longer accepts `phone`. Staff keep their own permission-gated paths. This also closed a hole: `/users/me/` used the full profile serializer, so any signed-in user could assign themselves any group. See [docs/business-rules.md](docs/business-rules.md#self-service-account-update). |
| 2026-12-13 | Refines the #694 rule (issue #696): a user can **add** an email or a phone through `PATCH/PUT /api/v1/users/me/` while the account has none, and can never change one once set (ignored, not rejected). The fill is a single conditional update so a parallel request cannot overwrite it; a new value starts unverified and no verification email is sent automatically. See [docs/business-rules.md](docs/business-rules.md#self-service-account-update). |
| 2026-12-13 | Login accepts an email, a username or a phone number (issue #698) through one shared lookup, `user_api/credentials.py`, used by the login endpoint and `EmailOrUsernameBackend` (order: email, username, phone). A local number is completed with the optional `USER_PHONE_LOGIN_PREFIX_SETTINGS` (default `+88`). An unverified phone can log in. An unknown credential and a wrong password both return `401 Invalid credential`; a correct password on an inactive account returns `403` and no tokens. `last_login` and rate limiting are left out (#663). See [docs/business-rules.md](docs/business-rules.md#login). |
| 2026-12-13 | The users list gets a `duplicate_phone` filter (issue #700), like `duplicate_email`. Because `User.phone` is unique it compares the *effective* phone, `User.phone` else `CustomerProfile.phone`, the same value the customers list uses, over every account. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-13 | Promotional SMS opt-out (issue #702), the first step of SMS campaigns: `CustomerProfile.sms_marketing_opt_out` (+ changed at / changed by). It only affects promotional SMS, never transactional ones. A customer changes it through `GET/PATCH /api/v1/customers/me/sms-preferences/`, staff through `PATCH /api/v1/customers/{id}/` (`change_customerprofile`). Campaign design agreed for the next steps: a campaign is one send (message or template, audience, schedule, status) under the existing SMS area; audience is all customers or selected customers, one SMS per distinct phone, opted-out numbers skipped and re-checked at send time; messages are sent batch by batch (default 100 every 60 seconds, set in `env.py`), never all at once; send now or schedule (Dhaka time); templates support `{first_name}`, `{full_name}`, `{store}` with a "Customer" fallback; no maximum number of recipients. See [docs/business-rules.md](docs/business-rules.md#promotional-sms-opt-out). |
| 2026-12-13 | SMS templates (issue #704), step 2 of SMS campaigns: `sms_api.SmsTemplate` (name unique case-insensitively, deleted names stay taken; soft delete) with `{first_name}`, `{full_name}`, `{store}` placeholders validated at save and filled by plain substitution (a missing name becomes "Customer"). `describe_sms` reports characters, GSM-7 or Unicode and SMS parts, so a campaign preview can warn about cost. Staff API `/api/v1/sms-templates/` behind model permissions, plus a stateless `preview`. See [docs/business-rules.md](docs/business-rules.md#sms-templates). |
| 2026-12-13 | SMS contact lists (issue #708), step 4 of SMS campaigns: `SmsContactList`/`SmsContact` hold imported numbers (CSV or pasted text, `phone` + optional `name`, preview before saving, a required "agreed to receive promotional SMS" confirmation recorded with who/when/source). A campaign audience can be `NONE` (lists only) or customers plus any number of lists, one SMS per distinct number, customers win over a contact with the same number. Imported numbers must match `USER_PHONE_PATTERN_SETTINGS`, so a spreadsheet-stripped leading 0 is reported invalid. `SmsDoNotMessage` blocks promotional SMS for any number (customer or contact), checked at start and again before every batch; there is no unsubscribe link or reply-STOP yet. A list in use by an unfinished campaign cannot be deleted; recipients copy the number and name, so history survives. See [docs/business-rules.md](docs/business-rules.md#imported-contact-lists-and-the-do-not-message-list). |
| 2026-12-13 | Contact import can add a spreadsheet-stripped leading 0 (issue #712), opt-in only: `add_leading_zero` (default `false`) retries an invalid number as `USER_PHONE_LOGIN_PREFIX_SETTINGS` + `0` + digits and accepts it only if it matches `USER_PHONE_PATTERN_SETTINGS`; `+`/`0` numbers are never touched, and the report counts `leading_zero_added` for the preview. Never automatic, because a stripped number cannot be told from a typo. See [docs/business-rules.md](docs/business-rules.md#imported-contact-lists-and-the-do-not-message-list). |
| 2026-12-14 | The customers list gets a `has_phone` filter (issue #716) that reads `User.phone` only, not the effective phone `duplicate_phone` uses: `true` keeps customers whose account has a phone, `false` those without. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-13 | Contact import accepts Excel `.xlsx` (issue #714) as well as CSV: `decode_upload` detects a workbook by its ZIP signature, reads the first sheet only (read-only, 100,000 rows, 10 columns) into CSV text for the one shared parser; old `.xls` is refused with a message. No new dependency (`openpyxl` was already required). See [docs/business-rules.md](docs/business-rules.md#imported-contact-lists-and-the-do-not-message-list). |
| 2026-12-14 | The customers list gets a `has_email` filter (issue #719) on `User.email`, like `has_phone`: `true` keeps customers whose account has an email, `false` those without. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-14 | The customers list gets a `phone_valid` filter (issue #723): it checks the phone the list shows (`User.phone`, else `CustomerProfile.phone`) with the shared phone rule; `true` is valid, `false` is a phone that is not valid, and a customer with no phone is in neither. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-14 | The customer list and detail return `User.phone` only, with no `CustomerProfile.phone` fallback (issue #726), and the phone search, `duplicate_phone` and `phone_valid` read `User.phone` only. Narrows the #675 rule; the staff-order phone check still uses the fallback. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-14 | Staff read a customer's addresses (issue #728) through read-only `GET /api/v1/customers/{id}/addresses/` (active addresses, shipping and billing, newest first), behind `customer_api.view_customerprofile` plus `customer_api.view_customeraddress`, like the cart and wishlist endpoints. See [docs/business-rules.md](docs/business-rules.md#customer-cart-and-wishlist-staff). |
| 2026-12-14 | Customers overview (issue #733): `GET /api/v1/customers/reports/overview/` (`view_customerprofile` + `view_sale`) for the admin customers page cards. Over active customer profiles: total and new in 7/30 days; ordering customers (a non-cancelled, non-returned active order, like the review rule) with conversion = ordering / total; repeat customers (2+ such orders) with repeat rate = repeat / ordering; reachable = valid `User.phone` or valid email, with the phone and email rates. See [docs/business-rules.md](docs/business-rules.md#customers-overview). |
| 2026-12-14 | Staff change a customer's phone (`User.phone`) through a separate endpoint, `PATCH /api/v1/customers/{id}/phone/` (issue #731), behind its own permission `customer_api.change_customer_phone` plus `view_customerprofile`, because the phone is also a login credential. Same stored-form and uniqueness rules as everywhere; replace only, never clear; customer accounts only (staff and owner phones stay in Users); the new phone starts unverified; `CustomerProfile.phone` is not touched. See [docs/business-rules.md](docs/business-rules.md#changing-a-customers-phone). |
| 2026-12-14 | `migrate_shipping_phone_to_user` (issue #737) fills an empty `User.phone` from the customer's active shipping addresses: the newest address whose phone converts to the stored form wins; never overwrites, safe to re-run, `--dry-run`/`--report`; skips and reports invalid, taken-by-another-user and claimed-by-several-customers rows; addresses and `CustomerProfile.phone` are untouched. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-15 | The customers list gets a `has_ordered` filter (issue #740) using the same qualifying orders as the overview's *ordering customers* (active, not `CANCELLED`/`RETURNED`), so the filtered count matches the card: `true` has ordered, `false` has not. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-15 | The customers list gets a `has_shipping_address` filter (issue #743): `true` keeps customers with at least one active, non-deleted `SHIPPING` address (billing, inactive and deleted ones do not count), `false` those without. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-16 | The customers list gets `repeat_customer` and `reachable` filters (issue #750) so the overview cards can filter it; they use the cards' own definitions, so a filtered count equals its card. See [docs/business-rules.md](docs/business-rules.md#user-phone). |
| 2026-12-13 | SMS campaigns (issue #706), step 3: `SmsCampaign` + `SmsCampaignRecipient` (audience snapshot, unique per phone) in `sms_api`. No `SmsLog` exists until a recipient's batch is dispatched, so the stale-SMS recovery job needs no campaign exclusion. A Beat tick (`dispatch-sms-campaigns`) starts due scheduled campaigns and sends one batch per campaign per gap (`SMS_CAMPAIGN_BATCH_SIZE` 100, `SMS_CAMPAIGN_BATCH_INTERVAL` 60 s, in `env.py`); progress is in the database, so restarts resume without resending. One SMS per distinct number (local and international forms are the same number); a number is skipped if any account with it opted out; opt-out is re-checked per batch. Timezone for naive schedule times and the quiet-hours warning is `SMS_CAMPAIGN_TIMEZONE` (default `Asia/Dhaka`), not hardcoded. `send_sms_campaign` gates send, schedule, cancel and test send. No delete or restore. See [docs/business-rules.md](docs/business-rules.md#sms-campaigns). |
| 2026-12-16 | SMS campaigns choose masked or non-masked sending (issue #753): `SmsCampaign.sender_type` (`MASKED` default, `NON_MASKED`), editable only in a draft and copied to every `SmsLog`; the Songbird provider omits `callerID` for non-masked, and the sender ID setting is required only for masked sending. Welcome, verification and test SMS stay masked (the staff test send may pass `sender_type`). Not a separate permission. See [docs/business-rules.md](docs/business-rules.md#sms-campaigns). |
| 2026-12-16 | Non-masked SMS (issue #755, corrects the issue #753 entry): the gateway refuses a message with no sender value (`-61`), so a non-masked message sends `SONGBIRD_SMS_NON_MASKED_CALLER_ID_SETTINGS`, a number that is not a registered mask, and the gateway delivers it from its own number at the non-masking rate. `SONGBIRD_SMS_CALLER_ID_SETTINGS` stays the masked sender; each is required only for its own mode. See [docs/business-rules.md](docs/business-rules.md#sms-campaigns). |
| 2026-12-16 | A scheduled SMS campaign can be edited and rescheduled (issue #757): `DRAFT` and `SCHEDULED` are editable and sendable (a scheduled one can get a new time or be sent now); `SENDING`, `COMPLETED` and `CANCELLED` stay locked. The edit and the start lock the row and re-check the status. Failed messages of a finished campaign are not retried. See [docs/business-rules.md](docs/business-rules.md#sms-campaigns). |
| 2026-12-16 | The SMS log list takes several statuses at once (issue #761): `GET /api/v1/sms-logs/?status=3,4` (comma-separated; a single value still works, an unknown one is a 400), for the admin multi-select status filter. See [docs/business-rules.md](docs/business-rules.md#sms). |
| 2026-12-16 | SMS summary cards (issue #764): `GET /api/v1/sms-logs/summary/` and `/sms-campaigns/summary/` give the admin pages their counts. Window `period` is `today` (local midnight in `SMS_CAMPAIGN_TIMEZONE`), `7d` (default), `30d` or `all`; the log summary ignores the `status` filter; failure rate is failed / (sent + failed) and `null` until something finishes; all messages count on the log summary, only campaign messages on the campaign one. See [docs/business-rules.md](docs/business-rules.md#sms). |
| 2026-12-16 | Lists and do-not-message summaries (issue #767): `GET /api/v1/sms-contact-lists/summary/` and `/sms-do-not-message/summary/` give the two admin pages their current totals (lists and numbers; blocked numbers and customers who opted out), behind each resource's `view` permission, with no period. See [docs/business-rules.md](docs/business-rules.md#sms). |
| 2026-12-16 | Customer verification flags (issue #770): a separate endpoint, `GET /api/v1/customers/{id}/verification/`, returns `email_verified` and `phone_verified` from one query (user joined, two `EXISTS` checks) instead of growing the customer list. Phone rule: a verified record for the *current* phone; email rule: same as the users API's `email_verified`. Behind `customer_api.view_customerprofile`. See [docs/business-rules.md](docs/business-rules.md#customer-cart-and-wishlist-staff). |
| 2026-12-16 | The customers list gets `phone_verified` and `email_verified` filters (issue #772) that use the same shared rules and `EXISTS` subqueries as the verification endpoint; `false` includes customers with no phone / no email. See [docs/business-rules.md](docs/business-rules.md#customer-cart-and-wishlist-staff). |
| 2026-12-17 | Product images get two derived WebP copies, `ProductImage.image_small` (400 px) and `image_medium` (800 px) (issue #774), made wherever the file is written (`set_product_image_resolution`), only when the original is larger, never failing an upload and never changing the original. Serializers return them next to `image` (null when absent); the `generate_product_image_variants` command fills existing images. See [docs/business-rules.md](docs/business-rules.md#image-sizes-small-and-medium). |
| 2026-12-17 | Stalled SMS campaigns (issue #777): a campaign is stalled when the dispatcher is overdue, `SENDING` with `next_batch_at`, or `SCHEDULED` with `scheduled_at`, more than `SMS_CAMPAIGN_STALL_AFTER` seconds (default 300, optional `SMS_CAMPAIGN_STALL_AFTER_SETTINGS`) in the past. Campaign list/detail return `stalled` and `overdue_seconds`; the campaigns summary returns `stalled`. Read-only: nothing is sent, resumed or cancelled. See [docs/business-rules.md](docs/business-rules.md#sms-campaigns). |
| 2026-12-17 | Email verification counts only for the address it was sent to (issue #779): `EmailVerification.email` records the address, set when the verification is created, and an email is verified when the account has an email and a verified record whose `email` equals the *current* email (case-insensitive), through `email_api.services.email_verification.is_email_verified` and the matching `EXISTS` in `customer_api`. A staff email change therefore makes the account unverified again, like the phone. Migration `0008` backfilled existing records with the account's email at that time, so no status changed on deploy. See [docs/business-rules.md](docs/business-rules.md#customer-cart-and-wishlist-staff). |
