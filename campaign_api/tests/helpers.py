import datetime
from decimal import Decimal

from django.utils import timezone

from campaign_api.constants import CampaignState, SelectionKind
from campaign_api.models import Campaign, CampaignProduct, CampaignSelection
from product_api.models import Brand, Product
from category_api.models import Category

D = Decimal
HOUR = datetime.timedelta(hours=1)


def make_product(name='P', price='1000.00', **kwargs):
    return Product.objects.create(
        name=name, current_selling_price=D(price), **kwargs,
    )


def make_campaign(
    name='Eid Sale', rule='PERCENTAGE', value='10', start=None, end=None,
    state=CampaignState.DRAFT, products=(), **kwargs,
):
    campaign = Campaign.objects.create(
        name=name,
        slug=name.lower().replace(' ', '-'),
        discount_type=rule,
        discount_value=D(value),
        start_at=start,
        end_at=end,
        state=state,
        **kwargs,
    )
    for product in products:
        CampaignSelection.objects.create(
            campaign=campaign, kind=SelectionKind.PRODUCT, product=product,
        )
    return campaign


def make_live(products, name='Live Sale', rule='PERCENTAGE', value='10',
              now=None):
    now = now or timezone.now()
    campaign = make_campaign(
        name=name, rule=rule, value=value, start=now - HOUR, end=now + HOUR,
        state=CampaignState.PUBLISHED, products=products,
    )
    for product in products:
        CampaignProduct.objects.create(
            campaign=campaign, product=product, is_manual=True,
        )
    return campaign


def make_category(name='Cat', parent=None):
    return Category.objects.create(
        name=name, slug=name.lower().replace(' ', '-'), parent=parent,
    )


def make_brand(name='Brand'):
    return Brand.objects.create(name=name, slug=name.lower())
