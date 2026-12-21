# product_api/utils/price_visibility.py


def can_see_upcoming_prices(user):
    """
    Whether ``user`` may see the price of an upcoming product.

    The rule (issue #803): you can see an upcoming product's price iff
    you can set it, i.e. you hold ``product_api.change_product``. Every
    place that shows or orders by a price must use this one rule, so a
    hidden price cannot leak through a side channel such as sorting
    (issue #817).
    """
    return bool(
        user
        and user.is_authenticated
        and user.has_perm('product_api.change_product')
    )
