from django.conf import settings
from django.utils.translation import get_language


COUNTRY_LABELS = {
    'AT': {'uk': 'Австрія', 'en': 'Austria'},
    'BE': {'uk': 'Бельгія', 'en': 'Belgium'},
    'BG': {'uk': 'Болгарія', 'en': 'Bulgaria'},
    'CZ': {'uk': 'Чехія', 'en': 'Czechia'},
    'ES': {'uk': 'Іспанія', 'en': 'Spain'},
    'FR': {'uk': 'Франція', 'en': 'France'},
    'GR': {'uk': 'Греція', 'en': 'Greece'},
    'HR': {'uk': 'Хорватія', 'en': 'Croatia'},
    'HU': {'uk': 'Угорщина', 'en': 'Hungary'},
    'IL': {'uk': 'Ізраїль', 'en': 'Israel'},
    'LV': {'uk': 'Латвія', 'en': 'Latvia'},
    'MY': {'uk': 'Малайзія', 'en': 'Malaysia'},
    'NL': {'uk': 'Нідерланди', 'en': 'Netherlands'},
    'PL': {'uk': 'Польща', 'en': 'Poland'},
    'SK': {'uk': 'Словаччина', 'en': 'Slovakia'},
    'UA': {'uk': 'Україна', 'en': 'Ukraine'},
}
COUNTRY_CODES_BY_NAME = {
    label.lower(): code
    for code, labels in COUNTRY_LABELS.items()
    for label in labels.values()
}
COUNTRY_CODES_BY_NAME.update({'czech republic': 'CZ', 'словаччнина': 'SK'})


def _place_parts(place):
    return [' '.join(part.lower().split()) for part in (place or '').split(',') if part.strip()]


def _country_code(country):
    return str(country.code or '') if country else ''


def _place_country_code(place):
    for part in _place_parts(place):
        code = COUNTRY_CODES_BY_NAME.get(part)
        if code:
            return code
    return ''


def tournament_country_data(tournament):
    country = tournament.country
    code = _place_country_code(tournament.place) or _country_code(country).upper()
    language = 'uk' if (get_language() or 'uk').startswith('uk') else 'en'
    name = COUNTRY_LABELS.get(code, {}).get(language) or (str(country.name or '') if country else '')
    return {'code': code, 'name': name}


def tournament_place_label(tournament, country_data):
    place = tournament.place or ''
    country_name = country_data['name']
    country_code = country_data['code']
    current_country = getattr(settings, 'CURRENT_COUNTRY', None)
    parts = _place_parts(place)

    if any(COUNTRY_CODES_BY_NAME.get(part) == country_code for part in parts):
        return country_name if len(parts) == 1 else place

    if (
        is_foreign_tournament(tournament) and
        country_name and
        country_code != current_country
    ):
        return ', '.join(part for part in (place, country_name) if part)

    return place or country_name or '—'


def is_foreign_tournament(tournament):
    if tournament.category == 'away':
        return True

    current_country = getattr(settings, 'CURRENT_COUNTRY', None)
    country_code = _country_code(tournament.country)
    return bool(country_code and current_country and country_code != current_country)
