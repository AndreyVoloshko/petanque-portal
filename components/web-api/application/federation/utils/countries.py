from django_countries import countries
from django.utils.translation import gettext_lazy as _


EU_COUNTRIES = [
    'AT', 'BE', 'BG', 'HR', 'CY', 'CZ', 'DK', 'EE', 'FI', 'FR',
    'DE', 'GR', 'HU', 'IE', 'IT', 'LV', 'LT', 'LU', 'MT', 'NL',
    'PL', 'PT', 'RO', 'SK', 'SI', 'ES', 'SE',
]

EXCLUDED_COUNTRIES = ['RU', 'BY', 'IR']


def get_ordered_country_choices(*, current_country=None):
    all_countries = [
        (code, str(name)) for code, name in countries
        if code not in EXCLUDED_COUNTRIES or code == current_country
    ]

    ukraine = [('UA', dict(all_countries)['UA'])]
    eu = sorted(
        [(code, name) for code, name in all_countries if code in EU_COUNTRIES],
        key=lambda item: item[1],
    )
    rest = sorted(
        [(code, name) for code, name in all_countries if code not in EU_COUNTRIES and code != 'UA'],
        key=lambda item: item[1],
    )

    return [
        ('', _('Select country')),
        (ukraine[0][1], ukraine),
        (_('EU countries'), eu),
        (_('Other countries'), rest),
    ]
