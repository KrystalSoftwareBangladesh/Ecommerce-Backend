# sale_api/migrations/0019_seed_sslcommerz_payment_method.py
"""
Seed the accounting infrastructure required for
SSLCommerz-paid orders, mirroring the Cash on
Delivery seed in 0012 (needed to import historical
WooCommerce orders paid through SSLCommerz,
issue #747).

Creates (idempotently):
- Cash/Bank for SSLCommerz (ASSET)
- SSLCommerz PaymentMethod linked to that account

This migration is safe for existing deployments
and repeated execution. It inspects for existing
accounts before creating and does not overwrite
existing configuration.
"""
from django.db import migrations


SSLCOMMERZ_CASH_NAME = 'Cash - SSLCommerz'
SSLCOMMERZ_CASH_TYPE = 'ASSET'
SSLCOMMERZ_CASH_DESC = (
    'Cash/bank account for payments collected '
    'through the SSLCommerz gateway.'
)

SSLCOMMERZ_PM_CODE = 'SSLCOMMERZ'
SSLCOMMERZ_PM_NAME = 'SSLCommerz'
SSLCOMMERZ_PM_DESC = (
    'Payment method for orders paid online through '
    'the SSLCommerz gateway.'
)


def _get_or_create_account(
    AccountModel, name, acc_type, description
):
    """
    Idempotent account provisioning. Looks up by
    name + account_type. Reactivates if inactive.
    Returns the account.
    """
    account = AccountModel.objects.filter(
        name=name,
        account_type=acc_type,
    ).order_by('id').first()

    if account:
        update_fields = []
        if not account.is_active:
            account.is_active = True
            update_fields.append('is_active')
        if account.deleted_at is not None:
            account.deleted_at = None
            update_fields.append('deleted_at')
        if update_fields:
            update_fields.append('updated_at')
            account.save(update_fields=update_fields)
        return account

    return AccountModel.objects.create(
        name=name,
        account_type=acc_type,
        description=description,
    )


def seed_sslcommerz_infrastructure(apps, schema_editor):
    AccountModel = apps.get_model(
        'account_api', 'ChartOfAccount'
    )
    PaymentMethod = apps.get_model(
        'sale_api', 'PaymentMethod'
    )

    cash_account = _get_or_create_account(
        AccountModel,
        SSLCOMMERZ_CASH_NAME,
        SSLCOMMERZ_CASH_TYPE,
        SSLCOMMERZ_CASH_DESC,
    )

    pm, created = PaymentMethod.objects.get_or_create(
        code=SSLCOMMERZ_PM_CODE,
        defaults={
            'name': SSLCOMMERZ_PM_NAME,
            'description': SSLCOMMERZ_PM_DESC,
            'default_account': cash_account,
            'allow_account_override': False,
            'sort_order': 110,
        },
    )

    if not created:
        # Only reactivate if inactive/deleted.
        # Do NOT overwrite default_account or
        # allow_account_override — preserve existing
        # admin configuration.
        update_fields = []
        if not pm.is_active:
            pm.is_active = True
            update_fields.append('is_active')
        if pm.deleted_at is not None:
            pm.deleted_at = None
            update_fields.append('deleted_at')
        if update_fields:
            update_fields.append('updated_at')
            pm.save(update_fields=update_fields)


class Migration(migrations.Migration):

    dependencies = [
        ('sale_api', '0018_sale_legacy_id'),
    ]

    operations = [
        migrations.RunPython(
            seed_sslcommerz_infrastructure,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
