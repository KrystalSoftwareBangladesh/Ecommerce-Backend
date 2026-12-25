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


def can_see_price_history(user):
    """
    Whether ``user`` may read a product's price history (issue #942).

    The history is internal audit data (past prices and the staff member
    who changed each one), so it follows the same rule as an upcoming
    price: you can see it iff you can set the price, i.e. you hold
    ``product_api.change_product``. For everyone else the product detail
    response leaves ``price_histories`` out altogether.
    """
    return can_see_upcoming_prices(user)
