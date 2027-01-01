# Project Structure

Mirrors the actual repository. Last verified 2026-12-22.

```text
Ecommerce-Backend/
├── AGENTS.md
├── README.md
├── manage.py
├── requirements.txt
├── .env.example                     # copied to EcommerceBackend/env.py
├── .flake8
├── test_nested_import.py            # manage.py shell script, not a test module
├── db_backup/                       # gitignored; hourly pg_dump output
│
├── .claude/
│   └── skills/
│       ├── accounting-operation/SKILL.md
│       ├── add-viewset-action/SKILL.md
│       ├── create-api/SKILL.md
│       └── create-model/SKILL.md
│
├── .github/
│   └── workflows/
│       ├── linter.yml
│       ├── deploy_bestcomputerhub_dev.yml
│       ├── deploy_zayrahlife_dev.yml.disable
│       └── deploy_bikkhato_dev.yml.disable
│
├── docs/
│   ├── architecture.md
│   ├── api-conventions.md
│   ├── api-request-logging-plan.md
│   ├── business-rules.md
│   ├── category-import-api.md
│   ├── checkout-api.md                # storefront checkout/order API contract
│   ├── cms-architecture.md            # CMS technical architecture & data model
│   ├── content-security-scanner-plan.md
│   ├── conventions.md
│   ├── deployment.md                  # Celery worker + Beat requirements
│   ├── domain-model.md
│   ├── phase-4-implementation-plan.md
│   ├── phase-4-implementation-spec.md
│   ├── phase-4-order-creation-audit.md
│   ├── project-structure.md
│   ├── promotions-plan.md             # roadmap: sales campaigns, free shipping,
│   │                                 # coupons, buy-X-get-Y (issue#957)
│   └── testing.md
│
├── EcommerceBackend/
│   ├── settings.py
│   ├── test_settings.py
│   ├── env.py                       # gitignored
│   ├── urls.py
│   ├── all_urls.py
│   ├── asgi.py
│   ├── wsgi.py
│   ├── celery.py                    # Celery app (autodiscovers tasks)
│   ├── health.py                    # GET /health: liveness + DB check
│   ├── tests.py                     # tests for health.py
│   ├── tasks.py                     # Celery: hourly pg_dump + backup cleanup
│   └── core/
│       ├── choices.py
│       ├── exceptions.py
│       ├── filter.py                # empty
│       ├── models.py
│       ├── pagination.py
│       ├── permission.py
│       ├── schema.py                # drf-spectacular hook: drops Wagtail's admin API from the schema
│       ├── phone.py                 # normalize_phone / is_valid_phone (issue#630)
│       ├── months.py                # last_month_starts / monthly_trend for monthly reports (issue#991)
│       └── serializers/fields.py    # AbsoluteImageField, AbsoluteFileField, LowercaseSlugField, PhoneField
│
├── banner_api/
│   ├── models/{banner.py,placement.py}
│   ├── serializers/{banner.py,placement.py}
│   ├── services/{banner.py,placement.py}
│   ├── views/v1/{banner.py,placement.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── filters/{banner.py,placement.py}
│   ├── admin.py
│   └── tests.py
│
├── blog_api/
│   ├── models/{choices.py,blog_post.py,blog_tag.py}
│   ├── serializers/{blog_post.py,blog_tag.py}
│   ├── services/{blog_post.py,blog_summary.py,blog_tag.py,seo_variables.py}
│   ├── views/v1/{blog_post.py,blog_tag.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── filters.py
│   ├── admin.py
│   └── tests/                       # package, not a flat tests.py
│       ├── factories.py
│       ├── {test_blog_summary.py,test_models.py,test_seo_variables.py,test_services.py}
│       └── {test_admin_blog_tag.py,test_api_blog_post.py,test_api_blog_tag.py}
│
├── email_api/                        # email log, verification, order notifications, templates, contact lists, campaigns
│   ├── models/{email_campaign.py,email_contact.py,email_log.py,email_template.py,email_verification.py,order_notification_recipient.py}
│   │                                 # email_campaign.py: EmailCampaign, EmailCampaignRecipient
│   │                                 # email_contact.py: EmailContactList, EmailContact, EmailDoNotMessage
│   ├── serializers/{email_campaign.py,email_contact.py,email_log.py,email_template.py,email_verification.py,order_notification_recipient.py}
│   ├── services/{attachments.py,campaign.py,campaign_health.py,contacts.py,email.py,email_verification.py,order_notification.py,summary.py,templates.py,unsubscribe.py}
│   ├── views/v1/{email_campaign.py,email_contact.py,email_log.py,email_template.py,order_notification_recipient.py,unsubscribe.py}
│   ├── urls/{__init__.py,v1.py}        # /api/v1/email-templates/, /email-do-not-message/, /email-contact-lists/, /email-logs/, /email-campaigns/, /email/unsubscribe/
│   ├── filters.py                   # EmailLogFilter (status=, email_type, provider, campaign)
│   ├── templates/emails/            # one .txt + .html pair per EmailType
│   ├── constants.py                 # EmailType, EmailStatus, template registry
│   ├── tasks.py                     # Celery send + stale-log recovery
│   ├── admin.py
│   └── tests.py
│
├── account_api/
│   ├── models/chart_of_account.py
│   ├── serializers/chart_of_account.py
│   ├── views/v1/chart_of_account.py
│   ├── urls/{__init__.py,v1.py}
│   ├── filters.py
│   ├── services.py
│   ├── admin.py
│   └── tests.py
│
├── cart_api/
│   ├── models/{cart.py,cart_item.py}
│   ├── serializers/{cart.py,cart_item.py}
│   ├── services/{cart.py,cart_item.py}
│   ├── views/v1/{cart.py,cart_item.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py
│   └── tests.py
│
├── shipping_api/                      # zones, zone rules, methods, rates
│   ├── models/{shipping_zone.py,shipping_method.py,shipping_rate.py}
│   ├── serializers/{shipping_zone.py,shipping_method.py,shipping_rate.py,shipping_option.py}
│   ├── services/shipping.py           # match_zone, get_shipping_options
│   ├── views/v1/{shipping_zone.py,shipping_method.py,shipping_rate.py,shipping_option.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py
│   └── tests.py
│
├── checkout_api/                      # no models — storefront checkout/orders
│   ├── services.py                    # validate, create, cancel, expire orders
│   ├── exceptions.py                  # IdempotencyConflict (409)
│   ├── tasks.py                       # expire_pending_orders_task (Beat)
│   ├── management/commands/expire_pending_orders.py
│   ├── serializers/{checkout.py,order.py}
│   ├── test_discount.py               # discount price through checkout
│   ├── views/v1/{checkout.py,order.py}
│   ├── urls/{__init__.py,v1.py}
│   └── tests.py
│
├── cms_api/                           # Wagtail CMS (issue#463)
│   ├── models/{__init__.py,cms_section.py,      # CmsSection snippet
│   │        cms_page.py,cms_page_section.py,    # CmsPage + rows
│   │        cms_navigation.py,                  # CmsNavigationMenu/Item
│   │        cms_media.py}                       # CmsMediaConfig singleton
│   ├── sections/{__init__.py,blocks.py,registry.py}  # type registry
│   ├── pages/{__init__.py,templates.py}         # page templates
│   ├── serializers/{__init__.py,cms_section.py,cms_page.py,
│   │        cms_redirect.py,cms_navigation.py,cms_media.py,
│   │        cms_audit_log.py}
│   ├── services/{__init__.py,cms_section.py,
│   │        pages.py,composition.py,paths.py,redirects.py,
│   │        preview.py,scheduling.py,navigation.py,media.py,
│   │        audit_log.py,cache.py}                 # public-response
│   │                                                 # caching (5C)
│   ├── views/{__init__.py,v1/{__init__.py,cms_section.py,cms_page.py,
│   │        cms_redirect.py,cms_preview.py,cms_navigation.py,
│   │        cms_media.py,cms_audit_log.py}}
│   ├── urls/{__init__.py,v1.py}       # /api/v1/cms/sections, section-types,
│   │                                 # pages, public/pages, public/sitemap,
│   │                                 # public/preview/{token}, redirects,
│   │                                 # navigation, public/navigation/{key},
│   │                                 # media/images, media/documents,
│   │                                 # media-config, audit-logs
│   ├── tasks.py                       # run_scheduled_publishing_task (Beat)
│   ├── tests/{__init__.py,factories.py,test_api_cms_section.py,
│   │        test_api_cms_section_lifecycle.py,test_api_section_types.py,
│   │        test_api_cms_page.py,test_api_cms_page_lifecycle.py,
│   │        test_api_cms_page_public.py,test_api_cms_redirects.py,
│   │        test_api_cms_page_scheduling.py,
│   │        test_api_cms_section_scheduling.py,test_api_cms_preview.py,
│   │        test_api_cms_sitemap.py,test_api_cms_navigation.py,
│   │        test_api_cms_media.py,test_api_cms_audit_log.py,
│   │        test_wagtail_admin_business_rules.py,
│   │        test_wagtail_admin_rbac.py,test_api_cms_cache.py}
│   ├── migrations/{0001_initial.py,
│   │        0002_cmspage_cmspagesection.py,
│   │        0003_cmsnavigationmenu_cmsnavigationitem.py,
│   │        0004_cmsmediaconfig.py}
│   ├── templates/cms_api/cms_section_preview.html
│   ├── management/commands/setup_cms_site.py
│   ├── wagtail_hooks.py               # snippet + log-action registration
│   ├── apps.py
│   └── admin.py                       # CmsNavigationMenu/Item, CmsMediaConfig
│
├── category_api/
│   ├── models/category.py
│   ├── serializers/{category.py,category_import.py,import.py}
│   ├── views/v1/{category.py,category_import.py,import.py}
│   ├── management/commands/{import_categories.py,clean_category_html_entities.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── filters.py
│   ├── services.py
│   ├── admin.py
│   └── tests.py
│
├── content_security_api/
│   ├── constants.py                 # SCANNER_VERSION and scan limits
│   ├── models/{choices.py,rule.py,scan.py,finding.py}
│   ├── serializers/{rule.py,scan.py,finding.py}
│   ├── services/
│   │   ├── {normalization.py,rules.py,scoring.py,scanner.py}
│   │   ├── {content_sources.py,review.py}
│   │   └── detectors/
│   │       ├── base.py
│   │       ├── {keyword.py,domain.py,html_tag.py,html_attribute.py}
│   │       └── {redirect.py,hidden_content.py,obfuscation.py}
│   ├── views/v1/{scan.py,finding.py,rule.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── management/commands/scan_content.py
│   ├── filters.py
│   ├── admin.py
│   └── tests/                       # package, not a flat tests.py
│       ├── factories.py
│       ├── {test_models.py,test_detectors.py,test_scoring.py}
│       └── {test_scanner.py,test_api.py}
│
├── customer_api/
│   ├── models/{customer.py,customer_address.py}
│   ├── serializers/{customer_profile.py,customer_address.py,customer_summary.py,customer_activity.py}
│   ├── services/{customer_address.py,customer_summary.py,customer_activity.py,profile_phone_migration.py,customer_staff.py,customer_phone.py,shipping_phone_migration.py,sms_preferences.py,customer_overview.py}
│   ├── phone_query.py               # database-side phone/email validity, shared by the filters and the overview
│   ├── views/v1/{customer_profile.py,customer_address.py,sms_preferences.py}
│   ├── management/commands/{import_customer_addresses.py,migrate_profile_phone_to_user.py,migrate_shipping_phone_to_user.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py
│   └── tests.py
│
├── inventory_api/
│   ├── models/inventory.py
│   ├── serializers/inventory.py
│   ├── views/v1/inventory.py
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py
│   └── tests.py
│
├── meta_api/
│   ├── models.py                    # CompanySettings singleton
│   ├── serializers/{company.py,moderation_status.py,sitemap.py}
│   ├── services/{company.py,moderation_status.py,sitemap.py}
│   ├── views/v1/{company.py,moderation_status.py,sitemap.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── migrations/0001_initial.py
│   ├── admin.py
│   └── tests.py                     # sitemap and company settings tests
│
├── origin_api/
│   ├── models/origin.py
│   ├── serializers/origin.py
│   ├── views/v1/origin.py
│   ├── urls/{__init__.py,v1.py}
│   └── admin.py                     # no tests.py
│
├── product_api/
│   ├── models/{product.py,product_image.py,brand.py,attribute.py}
│   ├── serializers/{product.py,product_image.py,brand.py,attribute.py,
│   │                  product_discount.py,campaign_summary.py}
│   ├── services/{product.py,brand.py,attribute.py,attribute_import.py,
│   │              pricing.py,        # resolve_price: campaign, own discount, regular
│   │              product_discount.py,
│   │              brand_storefront.py}  # brand page price range, categories
│   ├── views/v1/{product.py,product_image.py,brand.py,attribute.py}
│   ├── filters.py                   # ProductAttributeFilterBackend (attr_*)
│   ├── management/commands/{import_products.py,import_product_categories.py,
│   │                    import_short_description_attributes.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── tasks.py                     # Celery batch image-resolution recalc
│   ├── admin.py
│   ├── tests.py
│   └── {test_pricing.py,test_discount_api.py,    # discount price tests
│        test_brand_page_api.py}              # brand page endpoints
│
├── purchase_api/
│   ├── models/purchase.py
│   ├── serializers/purchase.py
│   ├── views/v1/purchase.py
│   ├── urls/{__init__.py,v1.py}
│   ├── services.py
│   ├── admin.py
│   └── tests.py
│
├── request_log_api/
│   ├── constants.py                 # headers, limits, sensitive key lists
│   ├── middleware.py                # RequestLogMiddleware
│   ├── models/{choices.py,request_log.py}
│   ├── serializers/request_log.py
│   ├── services/
│   │   ├── config.py                # REQUEST_LOG_* setting overrides
│   │   ├── sanitizer.py             # centralised recursive redaction
│   │   ├── client.py                # IP, User-Agent, client type
│   │   ├── builder.py               # request/response -> log event
│   │   └── storage.py               # RequestLogStorage abstraction
│   ├── views/v1/request_log.py
│   ├── urls/{__init__.py,v1.py}
│   ├── filters.py
│   ├── admin.py
│   └── tests/                       # package, not a flat tests.py
│       ├── urls.py                  # probe endpoints for middleware tests
│       ├── {test_sanitizer.py,test_client.py}
│       └── {test_middleware.py,test_api.py}
│
├── product_question_api/              # product Q&A / FAQ (issue#628)
│   ├── models/product_question.py     # ProductQuestion + status/source choices
│   ├── serializers/product_question.py
│   ├── services/product_question.py   # ask (guest account resolution), answer,
│   │                                 # publish, hide, storefront queryset
│   ├── views/v1/product_question.py   # staff ViewSet; storefront actions live
│   │                                 # on product_api's ProductViewSet
│   ├── urls/{__init__.py,v1.py}
│   ├── throttles.py                   # guest 5/hour, user 20/hour
│   ├── admin.py
│   └── tests.py
│
├── sms_api/                          # SMS gateway and log (issue#632)
│   ├── models/{sms_log.py,phone_verification.py,sms_template.py,
│   │          sms_campaign.py,
│   │          sms_contact.py}       # SmsLog (+ send_test_sms,
│   │                                 # check_sms_delivery); PhoneVerification;
│   │                                 # SmsTemplate; SmsCampaign, SmsCampaignRecipient;
│   │                                 # SmsContactList, SmsContact, SmsDoNotMessage
│   ├── filters.py                     # SmsLogFilter (multi-status filter)
│   ├── providers/                     # get_provider(); base.py, console.py,
│   │                                 # songbird.py (Songbird Telecom adapter)
│   ├── services/summary.py           # headline counts for the admin cards (issue #764)
│   ├── services/sms.py                # SmsService.queue/send, check_delivery,
│   │                                 # stale-log recovery, redaction
│   ├── services/phone_verification.py # request_code, confirm_code,
│   │                                 # is_phone_verified
│   ├── services/welcome.py            # queue_welcome_sms (sign-up)
│   ├── services/templates.py          # placeholders, render, SMS size
│   ├── services/campaign.py           # audience, start/schedule/cancel, batch dispatcher
│   ├── services/contacts.py           # CSV/text import parser and preview, lists, do-not-message
│   ├── serializers/{sms_log.py,phone_verification.py,sms_template.py,sms_campaign.py,
│   │               sms_contact.py}
│   ├── views/v1/sms_log.py            # /api/v1/sms-logs/ (+ send-test, check-status)
│   ├── views/v1/phone_verification.py # /api/v1/phone-verifications/ (read-only history)
│   ├── views/v1/sms_template.py       # /api/v1/sms-templates/ (+ preview)
│   ├── views/v1/sms_campaign.py       # /api/v1/sms-campaigns/ (+ preview, send, cancel, test-send)
│   ├── views/v1/sms_contact.py        # /api/v1/sms-contact-lists/ (+ import-preview, import, contacts),
│   │                                 # /api/v1/sms-do-not-message/
│   ├── urls/{__init__.py,v1.py}
│   ├── constants.py                   # SmsStatus, SmsType
│   ├── tasks.py                       # Celery send + stale-log recovery
│   ├── admin.py                       # read-only log
│   └── tests.py
│
├── price_watch_api/                  # competitor price tracking (issue#808)
│   ├── models/{choices.py,competitor.py,competitor_link.py,
│   │          price_snapshot.py}    # Competitor; CompetitorProductLink;
│   │                                 # CompetitorPriceSnapshot (history)
│   ├── serializers/{competitor.py,competitor_link.py,
│   │               comparison.py,price_snapshot.py}
│   ├── services/{fetchers.py,refresh.py,comparison.py}
│   │                                 # direct-HTTP fetch + price extraction;
│   │                                 # rate-limited refresh + circuit
│   │                                 # breaker; comparison arithmetic
│   ├── views/v1/{competitor.py,competitor_link.py,comparison.py}
│   ├── urls/{__init__.py,v1.py}      # /api/v1/price-watch/...
│   ├── tasks.py                      # Beat refresh + queued link refresh
│   ├── admin.py
│   └── tests/
│
├── analytics_api/                    # admin Analytics page support (issue#832)
│   ├── models/visitor_heartbeat.py   # VisitorHeartbeat: anonymous session
│   │                                 # presence, no store-specific logic
│   ├── serializers/{visitor_heartbeat.py,traffic.py}
│   ├── services/{presence.py,ga4.py} # presence.py: heartbeat upsert + count;
│   │                                 # ga4.py: Google Analytics Data API read,
│   │                                 # Redis-cached, "not configured" by default
│   ├── views/v1/analytics.py         # /api/v1/analytics/heartbeat/ (public),
│   │                                 # /live-visitors/, /traffic/
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py                      # read-only, matching request_log_api
│   └── tests.py
│
├── review_api/
│   ├── models/review.py
│   ├── serializers/review.py
│   ├── services/review.py
│   ├── views/v1/review.py
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py
│   └── tests.py
│
├── sale_api/
│   ├── models/{sale.py,payment_method.py}
│   ├── serializers/{sale.py,payment_method.py}
│   ├── views/v1/{sale.py,payment_method.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── services.py
│   ├── invoice.py          # invoice / order summary PDF (fpdf2)
│   ├── packing_slip.py     # packing slip PDF (reuses the invoice PDF base)
│   ├── fonts/              # Noto Sans + Noto Sans Bengali (OFL) for the invoice
│   ├── admin.py
│   └── tests.py
│
├── supplier_api/
│   ├── models/supplier.py
│   ├── serializers/supplier.py
│   ├── views/v1/supplier.py
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py
│   └── tests.py
│
├── transaction_api/
│   ├── models/transaction.py
│   ├── serializers/transaction.py
│   ├── views/v1/transaction.py
│   ├── urls/{__init__.py,v1.py}
│   ├── services.py
│   ├── admin.py
│   └── tests.py
│
├── user_api/
│   ├── models/user.py
│   ├── serializers/{user.py,auth.py,group.py,permission.py}
│   ├── views/v1/{user.py,auth.py,group.py,permission.py,phone_verification.py}
│   ├── urls/{__init__.py,v1.py}
│   ├── backends.py                  # EmailOrUsernameBackend
│   ├── credentials.py               # find_user_by_credential (login lookup)
│   ├── phone.py                     # User.phone validation (format, unique)
│   ├── admin.py
│   └── tests.py
│
├── wishlist_api/
│   ├── models/wishlist.py
│   ├── serializers/wishlist.py
│   ├── services/wishlist.py
│   ├── views/v1/wishlist.py
│   ├── urls/{__init__.py,v1.py}
│   ├── admin.py
│   └── tests.py
│
├── system_builder_api/                # PC/CC builder config + navigation (issue#604)
│   ├── models/builder.py              # Builder, BuilderStepGroup, BuilderStep,
│   │                                 # BuilderStepCategory
│   ├── serializers/{builder.py,builder_step.py,builder_step_group.py,
│   │        builder_step_category.py}
│   ├── services/{builder.py,builder_step.py,builder_step_group.py,
│   │        builder_step_category.py,
│   │        product_listing.py}       # get_step_eligible_products
│   ├── views/v1/{builder.py,builder_step.py,builder_step_group.py,
│   │        builder_step_category.py,
│   │        product_listing.py}       # BuilderStepProductListView (APIView)
│   ├── urls/{__init__.py,v1.py}       # /api/v1/system-builder/builders,
│   │                                 # builder-steps, builder-step-groups,
│   │                                 # builder-step-categories,
│   │                                 # builders/{slug}/steps/{step_slug}/products,
│   │                                 # builders/{slug}/step-groups
│   ├── admin.py
│   └── tests.py
│
├── campaign_api/                     # sales campaigns (issues#957, #959)
│   ├── constants.py                  # SalesCampaignState/Phase, selection kind, skip reasons
│   ├── models/{campaign.py,campaign_selection.py,
│   │          campaign_product.py}   # Campaign; CampaignSelection; CampaignProduct
│   ├── serializers/campaign.py       # write, list, detail, preview, public
│   ├── services/{campaign.py,        # create/update/clone/delete-draft
│   │            selection.py,        # resolve selections into products
│   │            publishing.py,       # preview, publish, refresh, cancel; overlap
│   │                                 # check under a row lock
│   │            rules.py,            # discount rule validation
│   │            status.py,           # live_q / live_campaigns (clock)
│   │            visibility.py}       # banner / CMS page visibility
│   ├── views/v1/campaign.py          # CampaignViewSet + public live/detail views
│   ├── urls/{__init__.py,v1.py}      # /api/v1/campaigns/ (+ /campaigns/public/...)
│   ├── filters.py                    # campaign list filters
│   ├── admin.py
│   └── tests/
│
├── scripts/                         # WooCommerce export, run outside Django
│   ├── export_woocommerce_categories.py
│   ├── export_woocommerce_products.py
│   └── export_woocommerce_product_categories.py
│
├── resources/                       # seed data consumed by management commands
│   ├── categories.json
│   ├── products.json
│   └── product_categories.json
│
├── media/                           # gitignored upload root
└── env/                             # gitignored virtualenv
```

Every app also has `apps.py`, `migrations/` and package `__init__.py` files,
omitted above for brevity.

## Notes

- `blog_api`, `content_security_api` and `request_log_api` are the only apps
  whose tests are a package rather than a flat `tests.py`. `.flake8` excludes
  `tests.py` by name, so these apps' test modules **are** linted.
- `request_log_api` is the only app that registers middleware
  (`RequestLogMiddleware`, in `MIDDLEWARE` directly after `CorsMiddleware`)
  and the only one with no create/update/delete route.
- `content_security_api/models/choices.py` holds choices shared by
  several model modules in that app; elsewhere choices sit in the model
  module itself.
- `category_api/serializers/import.py` and `category_api/views/v1/import.py`
  are near-duplicates of the `category_import.py` modules. They are not
  imported by any `__init__.py` and not routed.
- `product_api.services.get_storefront_product_queryset(user=...)` is the
  single storefront-visible Product queryset (annotations +
  prefetches `ProductListSerializer`/`ProductDetailSerializer` rely on).
  `ProductViewSet.get_queryset()` and
  `system_builder_api.services.get_step_eligible_products()` both call it;
  do not rebuild the same annotation set a third time elsewhere.
- `category_api.services.delete_category()` also blocks deleting a category
  still mapped to an active `system_builder_api.BuilderStepCategory`
  (imported locally inside the function to avoid a circular import, since
  `system_builder_api.models` imports `category_api.models.Category`).

## Rule

Whenever a file or folder is created, deleted, renamed or moved, update this
document in the same change.
