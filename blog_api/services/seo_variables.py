# blog_api/services/seo_variables.py
"""Resolve the Rank Math variables kept in migrated blog SEO text.

Posts imported from WordPress carry variables such as ``%sitename%`` in
``seo_title`` and ``seo_description``. They are resolved when a post is
served; the stored text is never rewritten. Unknown variables are left as
written.
"""
import re

from django.utils import timezone

from meta_api.services.company import get_company_profile

SEPARATOR = '-'

# The two misspelled year variables exist in the imported data.
YEAR_VARIABLES = ('currentyear', 'surrentyear', 'curentyear')

VARIABLE_PATTERN = re.compile(r'%([a-z_]+)%')


def resolve_seo_variables(text):
    """Return ``text`` with known ``%variable%`` tokens replaced."""
    if not text or '%' not in text:
        return text

    values = {}

    def value_for(name):
        if name in values:
            return values[name]
        if name == 'sitename':
            values[name] = get_company_profile().name
        elif name == 'sep':
            values[name] = SEPARATOR
        elif name in YEAR_VARIABLES:
            values[name] = str(timezone.localdate().year)
        else:
            values[name] = None
        return values[name]

    def replace(match):
        value = value_for(match.group(1))
        return match.group(0) if value is None else value

    resolved = VARIABLE_PATTERN.sub(replace, text)
    return re.sub(r'[ \t]{2,}', ' ', resolved).strip()
