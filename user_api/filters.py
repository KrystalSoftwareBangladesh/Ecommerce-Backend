# user_api/filters.py
import django_filters

from user_api.models import User


class UserFilter(django_filters.FilterSet):
    """
    Filters for the user list.
    """
    role = django_filters.NumberFilter(
        field_name='groups__id',
        help_text='Identifier of the role (Group) the user is assigned to',
    )

    class Meta:
        model = User
        fields = ['role']
