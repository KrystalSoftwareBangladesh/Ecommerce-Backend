# Ecommerce Backend
Complete backend for Ecommerce Platform's web application with management system.

## Prepared to Serve
- [Zayrah Life](https://ZayrahLife.rkshaon.info/)
- [Best Computer Hub](https://bestcomputerhub.com/)
- [bikkhato](https://bikkhato.rkshaon.info/)

## Swagger Documentations
- [Zayrah Life](https://apizayrahlife.rkshaon.info/docs/)
- [Best Computer Hub](https://apibestcomputerhub.rkshaon.info/docs/)
- [bikkhato](https://apibikkhato.rkshaon.info/docs/)

---

## Prerequisite
- Python 3
- PostgreSQL 16

---

## 📦 Installation

### Clone the repository
```bash
git clone git@github.com:KrystalSoftwareBangladesh/Ecommerce-Backend.git
cd Ecommerce-Backend
```

### Install dependency
If the existing virtual environment is already present, activate it:
```bash
source env/bin/activate
pip install -r requirements.txt
```

If the environment does not exist yet, create it once:
```bash
python3 -m venv env
source env/bin/activate
pip install -r requirements.txt
```

### Environment Setup
```bash
cp .env.example EcommerceBackend/env.py
```
And then update values based on your environment.

### Migration
```bash
python manage.py migrate
```

### Create Super User
```bash
python manage.py createsuperuser
```

### Run Celery Worker & Beat
```bash
celery -A EcommerceBackend worker --loglevel=info
```
```bash
celery -A EcommerceBackend beat --loglevel=info
```

### Seeding Data
Export categories
```bash
python scripts/export_woocommerce_categories.py
```
Import categories
```bash
python manage.py import_categories resources/categories.json
```
Export products
```bash
python scripts/export_woocommerce_products.py
```
Clean category name, description
```bash
python manage.py clean_category_html_entities
```
Import products
```bash
python manage.py import_products resources/products.json
```
Export products and categories mapping
```bash
python scripts/export_woocommerce_product_categories.py
```
Map products and categories
```bash
python manage.py import_product_categories resources/product_categories.json
```
Export product images
```bash
python scripts/export_woocommerce_product_images.py
```
Import product images and map
```bash
python manage.py import_product_images \
    resources/product_images.json \
    --workers 25
```
You can adjust number of worker.

Create the small (400px) and medium (800px) copies of product images that the storefront uses on phones. New uploads get them automatically; run this once after deploying to fill the existing images (safe to re-run; it skips images that already have copies or are no larger than 400px). Preview first:
```bash
python manage.py generate_product_image_variants --dry-run
```
Then create them (`--limit 100` to try a few first, `--all` to rebuild every image):
```bash
python manage.py generate_product_image_variants
```
The originals are never changed. It reads and writes files in `MEDIA_ROOT`, so run it on the server that stores the images.

Import blog tags
```bash
python scripts/export_woocommerce_blog_tags.py
```
Export blog tags
```bash
python manage.py import_blog_tags resources/blog_tags.json
```
Import blog posts
```bash
python scripts/export_woocommerce_blog_posts.py
```
Export blog posts
```bash
python scripts/export_woocommerce_blog_posts.py
```
Import blog posts
```bash
python manage.py import_blog_posts resources/blog_posts.json
```
Export tags and posts mapping
```bash
python scripts/export_woocommerce_blog_post_tags.py
```
Map tags and posts
```bash
python manage.py import_blog_post_tags resources/blog_post_tags.json
```
Export blog post categories
```bash
python scripts/export_woocommerce_blog_categories.py
```
Import & reconcile blog post categories with product categories
```bash
python manage.py import_blog_categories resources/blog_categories.json
```
Export categories and blog posts mapping
```bash
python scripts/export_woocommerce_blog_post_categories.py
```
Map blog posts and categories
```bash
python manage.py import_blog_post_categories resources/blog_post_categories.json
```
Export blog post images
```bash
python scripts/export_woocommerce_blog_post_images.py
```
Import blog post images and map
```bash
python manage.py import_blog_post_images \
    resources/blog_post_images.json \
    --workers 5
```
Export users
```bash
python scripts/export_woocommerce_users.py
```
Import users & customers
```bash
python manage.py import_users resources/users.json
```
Export map of blog posts and authors
```bash
python scripts/export_woocommerce_blog_post_authors.py
```
Map blog posts and authors
```bash
python manage.py import_blog_post_authors resources/blog_post_authors.json
```
Export brands
```bash
python scripts/export_woocommerce_brands.py
```
Import brands
```bash
python manage.py import_brands resources/brands.json
```
Export map of products and brands
```bash
python scripts/export_woocommerce_product_brands.py
```
Map brands and products
```bash
python manage.py import_product_brands resources/product_brands.json
```
Export brand images
```bash
python scripts/export_woocommerce_brand_images.py
```
Import and map brand images
```bash
python manage.py import_brand_images resources/brand_images.json
```
Export brand metadata
```bash
python scripts/export_woocommerce_brand_metadata.py
```
Import and map brand metadata
```bash
python manage.py import_brand_metadata resources/brand_metadata.json
```
Import product attributes from the `Key: Value` bullets of `short_description` (run after products are imported). Preview first; the CSV lists each attribute with its products, values and samples:
```bash
python manage.py import_short_description_attributes --dry-run \
    --report attributes_report.csv
```
Then import:
```bash
python manage.py import_short_description_attributes
```
Safe to re-run: it only adds missing values and never changes `short_description`. Attributes are created as specification-only; turn on the storefront filters you want in the admin. Optional: `--category <id>`, `--limit <n>`, `--min-products <n>` (skip keys used by fewer than N products).
Export customer addresses
```bash
python scripts/export_woocommerce_customer_addresses.py
```
Import and map customer addresses
```bash
python manage.py import_customer_addresses
```
Export historical orders (requires `import_users` and `import_products` to have already been run):
```bash
python scripts/export_woocommerce_orders.py
```
Import historical orders. Preview first; nothing is committed:
```bash
python manage.py import_orders resources/orders.json --dry-run
```
Then import:
```bash
python manage.py import_orders resources/orders.json
```
Matched by `Sale.legacy_id`, so it is safe to re-run: an order already imported is skipped. A guest checkout is matched to an existing customer by email first; only creates a new customer when none matches. Each order is imported in its own savepoint, so one bad order (e.g. a referenced product that was never imported) is reported and skipped without affecting the rest.
Copy customer phone numbers onto user accounts (`CustomerProfile.phone` to `User.phone`). Preview first; the CSV lists every profile that cannot be copied and why:
```bash
python manage.py migrate_profile_phone_to_user --dry-run \
    --report phone_report.csv
```
Then copy:
```bash
python manage.py migrate_profile_phone_to_user
```
It only fills users that have no phone, never overwrites, never changes `CustomerProfile.phone`, and is safe to re-run. Resolve the rows in the report (invalid number, user already has another phone, number taken by another user, number claimed by several profiles), then run it again. Optional: `--report-all` also lists the rows that are ready.
Fill the phone of customers that still have none from their shipping address (run after the command above). Preview first; the CSV lists every customer that cannot be filled and why:
```bash
python manage.py migrate_shipping_phone_to_user --dry-run \
    --report shipping_phone_report.csv
```
Then fill:
```bash
python manage.py migrate_shipping_phone_to_user
```
Only customers whose `User.phone` is empty are looked at; the newest active shipping address with a usable phone is used. It never overwrites a phone, never changes the addresses or `CustomerProfile.phone`, and is safe to re-run. In the report, `candidates` above 1 means the customer's shipping addresses had several different phones and the newest was picked, so review those rows; also resolve the invalid, taken and claimed-by-several rows, then run it again.
Export CMS pages
```bash
python scripts/export_cms_pages.py
```
Import CMS pages
```bash
python manage.py import_cms_pages resources/cms_pages.json --home-id <legacy_id>
```
`--home-id` is required: it is the `legacy_id` of the exported page that
becomes the site's home page (it must be published). The command fails
with a clear message if no page in the file has that id.

If your Wagtail site hostname differs:
```bash
python manage.py import_cms_pages resources/cms_pages.json \
    --home-id <legacy_id> --site-hostname localhost
```
