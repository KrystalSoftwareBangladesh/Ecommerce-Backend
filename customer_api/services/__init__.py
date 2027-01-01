# customer_api/services/__init__.py
from .customer_address import (  # noqa: F401
    get_customer_profile,
    get_or_create_customer_profile,
    list_addresses,
    create_address,
    update_address,
    delete_address,
)
from .customer_staff import convert_customer_to_staff  # noqa: F401
from .customer_phone import change_customer_phone  # noqa: F401
from .sms_preferences import set_sms_marketing_opt_out  # noqa: F401
from .customer_summary import get_customer_summary  # noqa: F401
from .customer_overview import (  # noqa: F401
    get_customer_overview,
    get_signup_report,
    get_monthly_signup_report,
)
from .customer_verification import (  # noqa: F401
    get_customer_verification,
)
from .customer_activity import (  # noqa: F401
    get_customer_cart,
    list_customer_wishlist,
)
