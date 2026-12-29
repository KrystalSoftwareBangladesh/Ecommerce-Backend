# campaign_api/services/campaign.py
"""Create, edit, clone and delete campaigns (publishing is separate)."""
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import ValidationError

from campaign_api.constants import (
    CampaignPhase, CampaignState, RESERVED_SLUGS, SelectionKind,
)
from campaign_api.models import Campaign, CampaignSelection
from campaign_api.models.campaign import campaign_phase
from campaign_api.services import publishing
from campaign_api.services.rules import validate_rule

# What a live campaign may still change (prices must not move under
# customers); the end may only be moved through the overlap check.
LIVE_EDITABLE_FIELDS = {
    'name', 'description', 'note', 'banners', 'cms_page', 'end_at',
}


def unique_slug(name, exclude_pk=None):
    base = slugify(name)[:200] or 'campaign'
    if base in RESERVED_SLUGS:
        base = f'{base}-campaign'
    slug, n = base, 2
    while Campaign.objects.filter(slug__iexact=slug).exclude(
        pk=exclude_pk,
    ).exists():
        slug = f'{base}-{n}'
        n += 1
    return slug


def validate_slug(slug, exclude_pk=None):
    slug = (slug or '').lower()
    if slug in RESERVED_SLUGS:
        raise ValidationError({'slug': f'"{slug}" is reserved.'})
    if Campaign.objects.filter(slug__iexact=slug).exclude(
        pk=exclude_pk,
    ).exists():
        raise ValidationError({'slug': 'This slug is already in use.'})
    return slug


def _validate_window(start_at, end_at):
    if start_at and end_at and end_at <= start_at:
        raise ValidationError(
            {'end_at': 'The end must be after the start.'}
        )


def _validate_selections(selections):
    for item in selections:
        if item.get('override_type') or item.get(
            'override_value'
        ) is not None:
            if item['kind'] != SelectionKind.PRODUCT:
                raise ValidationError(
                    {'selections': 'Only a product can have an override.'}
                )
            validate_rule(
                item.get('override_type'), item.get('override_value'),
                field='selections',
            )


def _replace_selections(campaign, selections):
    CampaignSelection.objects.filter(campaign=campaign).delete()
    CampaignSelection.objects.bulk_create([
        CampaignSelection(
            campaign=campaign,
            kind=item['kind'],
            product=item.get('product'),
            category=item.get('category'),
            brand=item.get('brand'),
            include_descendants=item.get('include_descendants', True),
            override_type=item.get('override_type') or '',
            override_value=item.get('override_value'),
        )
        for item in selections
    ])


@transaction.atomic
def create_campaign(*, validated_data, user):
    """Always creates a draft; publishing is its own action."""
    data = dict(validated_data)
    banners = data.pop('banners', [])
    selections = data.pop('selections', [])
    validate_rule(data['discount_type'], data['discount_value'])
    _validate_window(data.get('start_at'), data.get('end_at'))
    _validate_selections(selections)
    data['slug'] = (
        validate_slug(data['slug']) if data.get('slug')
        else unique_slug(data['name'])
    )
    data.pop('state', None)
    campaign = Campaign.objects.create(
        state=CampaignState.DRAFT, created_by=user, updated_by=user, **data,
    )
    campaign.banners.set(banners)
    _replace_selections(campaign, selections)
    return campaign


def _unlink_finished(campaign, validated_data, phase, user):
    """
    The one edit an ended or cancelled campaign still takes: removing its
    banner and page links, so a page it points at can be deleted. Nothing
    else changes, and nothing can be linked.
    """
    article = 'An' if phase == CampaignPhase.ENDED else 'A'
    refusal = (
        f'{article} {phase.lower()} campaign cannot be edited, except to '
        f'unlink its banners and page. Clone it to run it again.'
    )
    data = dict(validated_data)
    banners = data.pop('banners', None)
    has_page = 'cms_page' in data
    page = data.pop('cms_page', None)
    if data or (banners is None and not has_page):
        raise ValidationError(refusal)
    if banners is not None and not (
        {banner.pk for banner in banners}
        <= set(campaign.banners.values_list('pk', flat=True))
    ):
        raise ValidationError(
            {'banners': 'A finished campaign can only lose banners, '
                        'not gain them.'}
        )
    if has_page and page is not None and page != campaign.cms_page:
        raise ValidationError(
            {'cms_page': 'A finished campaign can only lose its page, '
                         'not get a new one.'}
        )
    if banners is not None:
        campaign.banners.set(banners)
    if has_page:
        campaign.cms_page = page
    campaign.updated_by = user
    campaign.save()
    return campaign, []


@transaction.atomic
def update_campaign(*, campaign, validated_data, user):
    """
    Edit a campaign by phase: a draft or scheduled campaign is fully
    editable, a live one only its name, text, banners, page and end;
    an ended or cancelled one not at all.
    """
    campaign = Campaign.objects.select_for_update().get(pk=campaign.pk)
    if not campaign.is_active:
        raise ValidationError('This campaign was deleted.')
    now = timezone.now()
    phase = campaign_phase(campaign, now)
    if phase in (CampaignPhase.ENDED, CampaignPhase.CANCELLED):
        return _unlink_finished(campaign, validated_data, phase, user)
    data = dict(validated_data)
    if phase == CampaignPhase.LIVE:
        blocked = sorted(set(data) - LIVE_EDITABLE_FIELDS)
        if blocked:
            raise ValidationError({
                field: 'Cannot be changed while the campaign is live.'
                for field in blocked
            })
    banners = data.pop('banners', None)
    selections = data.pop('selections', None)
    data.pop('state', None)

    new_type = data.get('discount_type', campaign.discount_type)
    new_value = data.get('discount_value', campaign.discount_value)
    if 'discount_type' in data or 'discount_value' in data:
        validate_rule(new_type, new_value)
    start_at = data.get('start_at', campaign.start_at)
    end_at = data.get('end_at', campaign.end_at)
    _validate_window(start_at, end_at)
    if selections is not None:
        _validate_selections(selections)
    if 'slug' in data:
        data['slug'] = validate_slug(data['slug'], campaign.pk)
    if phase != CampaignPhase.DRAFT and (
        'start_at' in data or 'end_at' in data
    ):
        if start_at is None or end_at is None:
            raise ValidationError('A published campaign needs both dates.')
        if end_at <= now:
            raise ValidationError(
                {'end_at': 'The end must be in the future.'}
            )
        if phase == CampaignPhase.LIVE and 'start_at' in data:
            raise ValidationError(
                {'start_at': 'A live campaign has already started.'}
            )

    dates_changed = (
        phase != CampaignPhase.DRAFT
        and (start_at != campaign.start_at or end_at != campaign.end_at)
    )
    for field, value in data.items():
        setattr(campaign, field, value)
    campaign.updated_by = user
    campaign.save()
    if banners is not None:
        campaign.banners.set(banners)
    if selections is not None:
        _replace_selections(campaign, selections)

    left_out = {}
    if phase != CampaignPhase.DRAFT:
        if selections is not None:
            # Re-resolve the stored list under the (possibly new)
            # window. New dates that clash on a stored product refuse
            # the whole edit; products only the new selection brings in
            # are left out and reported.
            left_out = publishing.rebuild_products(
                campaign, refuse_on_conflict=dates_changed,
            )
        elif dates_changed:
            # Dates only: never re-resolve, so an end moved on a live
            # campaign cannot add or drop products without a refresh.
            publishing.check_new_dates(campaign)
    return campaign, publishing.left_out_rows(left_out)


@transaction.atomic
def delete_campaign(*, campaign, user):
    """Soft delete a draft; a published campaign is cancelled instead."""
    campaign = Campaign.objects.select_for_update().get(pk=campaign.pk)
    if campaign.state != CampaignState.DRAFT:
        raise ValidationError(
            'Only a draft can be deleted. Cancel a published campaign '
            'or let it end.'
        )
    # A soft-deleted draft must not hold the page: the FK is PROTECT.
    campaign.cms_page = None
    campaign.updated_by = user
    campaign.is_active = False
    campaign.deleted_at = timezone.now()
    campaign.save(update_fields=[
        'cms_page', 'updated_by', 'is_active', 'deleted_at', 'updated_at',
    ])
    return campaign


@transaction.atomic
def clone_campaign(*, campaign, user):
    """A new draft with the same rule, selection and links, no dates."""
    name = f'{campaign.name} (copy)'[:200]
    copy = Campaign.objects.create(
        name=name,
        slug=unique_slug(name),
        description=campaign.description,
        note=campaign.note,
        state=CampaignState.DRAFT,
        discount_type=campaign.discount_type,
        discount_value=campaign.discount_value,
        cms_page=campaign.cms_page,
        created_by=user,
        updated_by=user,
    )
    copy.banners.set(campaign.banners.all())
    CampaignSelection.objects.bulk_create([
        CampaignSelection(
            campaign=copy,
            kind=s.kind,
            product_id=s.product_id,
            category_id=s.category_id,
            brand_id=s.brand_id,
            include_descendants=s.include_descendants,
            override_type=s.override_type,
            override_value=s.override_value,
        )
        for s in campaign.selections.all()
    ])
    return copy
