# campaign_api/services/publishing.py
"""Preview, publish, refresh and cancel a campaign.

A product is in at most one published campaign at any moment. The check
runs here, inside a transaction, with the campaign and the candidate
products locked (SQLite, used by the tests, ignores the locks; there is
no database range constraint because Django's is PostgreSQL-only).
"""
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from campaign_api.constants import CampaignPhase, CampaignState, SkipReason
from campaign_api.models import Campaign, CampaignProduct
from campaign_api.models.campaign import campaign_phase
from campaign_api.services.selection import resolve_selection
from product_api.models import Product
from product_api.services.pricing import discounted_price


def _rule_for(campaign, override_type, override_value):
    if override_type and override_value is not None:
        return override_type, override_value
    return campaign.discount_type, campaign.discount_value


def skip_reason(campaign, product, override_type, override_value):
    """Why ``product`` would not be discounted by ``campaign``, or None."""
    if product.is_upcoming:
        return SkipReason.UPCOMING
    if product.is_out_of_stock:
        return SkipReason.OUT_OF_STOCK
    rule_type, rule_value = _rule_for(campaign, override_type, override_value)
    if discounted_price(
        product.current_selling_price, rule_type, rule_value,
    ) is None:
        return SkipReason.AMOUNT_NOT_BELOW_PRICE
    return None


def find_conflicts(campaign, product_ids, start_at, end_at, now=None):
    """
    ``{product_id: other_campaign}`` for products already in another
    published campaign whose dates overlap ``[start_at, end_at)``.
    """
    if not product_ids or start_at is None or end_at is None:
        return {}
    now = now or timezone.now()
    rows = CampaignProduct.objects.filter(
        product_id__in=list(product_ids),
        campaign__state=CampaignState.PUBLISHED,
        campaign__is_active=True,
        campaign__start_at__lt=end_at,
        campaign__end_at__gt=max(start_at, now),
    ).exclude(campaign_id=campaign.pk).select_related('campaign')
    return {row.product_id: row.campaign for row in rows}


def preview(campaign):
    """What the campaign would cover, without writing anything."""
    resolved = resolve_selection(campaign)
    products = {
        p.pk: p for p in Product.objects.filter(pk__in=list(resolved))
    }
    conflicts = find_conflicts(
        campaign, list(products), campaign.start_at, campaign.end_at,
    )
    skipped = []
    discounted = 0
    for pk in sorted(products):
        product = products[pk]
        override_type, override_value, _ = resolved[pk]
        if pk in conflicts:
            skipped.append({
                'product_id': pk,
                'product_name': product.name,
                'reason': SkipReason.IN_OTHER_CAMPAIGN,
                'campaign_id': conflicts[pk].pk,
                'campaign_name': conflicts[pk].name,
            })
            continue
        reason = skip_reason(campaign, product, override_type, override_value)
        if reason:
            skipped.append({
                'product_id': pk,
                'product_name': product.name,
                'reason': reason,
                'campaign_id': None,
                'campaign_name': '',
            })
        else:
            discounted += 1
    return {
        'matched_count': len(products),
        'discounted_count': discounted,
        'skipped_count': len(skipped),
        'skipped': skipped,
        'dates_checked': (
            campaign.start_at is not None and campaign.end_at is not None
        ),
    }


def _lock_products(ids):
    """Lock the candidate products in primary-key order (no joins or
    DISTINCT, which PostgreSQL refuses to lock)."""
    return set(
        Product.objects.select_for_update().filter(
            pk__in=list(ids),
        ).order_by('pk').values_list('pk', flat=True)
    )


def _refuse_clashes(clashing):
    if not clashing:
        return
    names = dict(
        Product.objects.filter(pk__in=list(clashing))
        .values_list('pk', 'name')
    )
    raise ValidationError({
        'detail': (
            'The new dates overlap another campaign on products '
            'already in this one.'
        ),
        'conflicts': [
            {
                'product_id': pk,
                'product_name': names.get(pk, ''),
                'campaign_id': c.pk,
                'campaign_name': c.name,
            }
            for pk, c in sorted(clashing.items())
        ],
    })


def check_new_dates(campaign, now=None):
    """
    Refuse the campaign's (already assigned) dates if they overlap another
    published campaign on a product already stored for it. The stored list
    is not re-resolved: a date change never adds or removes products.
    """
    now = now or timezone.now()
    stored = set(
        CampaignProduct.objects.filter(campaign=campaign)
        .values_list('product_id', flat=True)
    )
    _lock_products(stored)
    _refuse_clashes(find_conflicts(
        campaign, stored, campaign.start_at, campaign.end_at, now,
    ))


def rebuild_products(campaign, *, refuse_on_conflict=False, now=None):
    """
    Re-resolve the selection and store the product list. Products in an
    overlapping published campaign are left out. With
    ``refuse_on_conflict`` (a date change) a clash on a product already
    stored raises instead. Returns the left-out conflicts.
    """
    now = now or timezone.now()
    resolved = resolve_selection(campaign)
    _lock_products(resolved)
    conflicts = find_conflicts(
        campaign, list(resolved), campaign.start_at, campaign.end_at, now,
    )
    if refuse_on_conflict:
        existing = set(
            CampaignProduct.objects.filter(campaign=campaign)
            .values_list('product_id', flat=True)
        )
        _refuse_clashes({
            pk: c for pk, c in conflicts.items() if pk in existing
        })
    keep = {pk: v for pk, v in resolved.items() if pk not in conflicts}
    CampaignProduct.objects.filter(campaign=campaign).exclude(
        product_id__in=list(keep),
    ).delete()
    current = {
        row.product_id: row
        for row in CampaignProduct.objects.filter(campaign=campaign)
    }
    to_create, to_update = [], []
    for pk, (o_type, o_value, manual) in keep.items():
        row = current.get(pk)
        if row is None:
            to_create.append(CampaignProduct(
                campaign=campaign, product_id=pk, override_type=o_type,
                override_value=o_value, is_manual=manual,
            ))
        elif (
            (row.override_type, row.override_value, row.is_manual)
            != (o_type, o_value, manual)
        ):
            row.override_type = o_type
            row.override_value = o_value
            row.is_manual = manual
            to_update.append(row)
    CampaignProduct.objects.bulk_create(to_create)
    if to_update:
        CampaignProduct.objects.bulk_update(
            to_update, ['override_type', 'override_value', 'is_manual'],
        )
    return conflicts


def _locked(campaign):
    return Campaign.objects.select_for_update().get(pk=campaign.pk)


def left_out_rows(conflicts):
    names = dict(
        Product.objects.filter(pk__in=list(conflicts))
        .values_list('pk', 'name')
    )
    return [
        {
            'product_id': pk,
            'product_name': names.get(pk, ''),
            'reason': SkipReason.IN_OTHER_CAMPAIGN,
            'campaign_id': other.pk,
            'campaign_name': other.name,
        }
        for pk, other in sorted(conflicts.items())
    ]


def _result(campaign, conflicts):
    products = list(
        CampaignProduct.objects.filter(campaign=campaign)
        .select_related('product')
    )
    discounted = sum(
        1 for row in products
        if skip_reason(
            campaign, row.product, row.override_type, row.override_value,
        ) is None
    )
    return {
        'product_count': len(products),
        'discounted_count': discounted,
        'left_out': left_out_rows(conflicts),
    }


@transaction.atomic
def publish(*, campaign, user, start_now=False):
    campaign = _locked(campaign)
    if not campaign.is_active:
        raise ValidationError('This campaign was deleted.')
    if campaign.state != CampaignState.DRAFT:
        raise ValidationError('Only a draft can be published.')
    now = timezone.now()
    if start_now:
        campaign.start_at = now
    missing = [
        label for label, value in (
            ('a start', campaign.start_at), ('an end', campaign.end_at),
        ) if value is None
    ]
    if missing:
        message = (
            f'This campaign needs {" and ".join(missing)} before it can '
            'be published.'
        )
        if campaign.start_at is None:
            message += ' Set a start time, or choose "Start now".'
        raise ValidationError(message)
    if campaign.end_at <= now:
        raise ValidationError({'end_at': 'The end must be in the future.'})
    if campaign.end_at <= campaign.start_at:
        raise ValidationError(
            {'end_at': 'The end must be after the start.'}
        )
    conflicts = rebuild_products(campaign, now=now)
    outcome = _result(campaign, conflicts)
    if outcome['discounted_count'] == 0:
        # Raising rolls the whole transaction back, including the rows
        # rebuilt above.
        raise ValidationError(
            'No product in this campaign can be discounted. Check the '
            'selection with a preview.'
        )
    campaign.state = CampaignState.PUBLISHED
    campaign.published_at = now
    campaign.published_by = user
    campaign.updated_by = user
    campaign.save()
    return campaign, outcome


@transaction.atomic
def refresh_products(*, campaign, user):
    campaign = _locked(campaign)
    phase = campaign_phase(campaign)
    if phase not in (CampaignPhase.SCHEDULED, CampaignPhase.LIVE):
        raise ValidationError(
            'Products can be refreshed only while the campaign is '
            'scheduled or live.'
        )
    conflicts = rebuild_products(campaign)
    campaign.updated_by = user
    campaign.save(update_fields=['updated_by', 'updated_at'])
    return campaign, _result(campaign, conflicts)


@transaction.atomic
def cancel(*, campaign, user):
    """End a scheduled or live campaign now: prices, banners and the
    page stop applying; nothing is deleted."""
    campaign = _locked(campaign)
    phase = campaign_phase(campaign)
    if phase not in (CampaignPhase.SCHEDULED, CampaignPhase.LIVE):
        raise ValidationError(
            'Only a scheduled or live campaign can be cancelled.'
        )
    now = timezone.now()
    campaign.state = CampaignState.CANCELLED
    campaign.cancelled_at = now
    campaign.cancelled_by = user
    campaign.updated_by = user
    campaign.save()
    return campaign
