import re

from django.conf import settings
from django.utils.translation import get_language


_SPACES_RE = re.compile(r'\s+')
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
COUNTRY_ALIASES = {
    'австрія': 'AT',
    'austria': 'AT',
    'бельгія': 'BE',
    'belgium': 'BE',
    'болгарія': 'BG',
    'bulgaria': 'BG',
    'croatia': 'HR',
    'czech republic': 'CZ',
    'czechia': 'CZ',
    'греція': 'GR',
    'greece': 'GR',
    'hungary': 'HU',
    'іспанія': 'ES',
    'ізраїль': 'IL',
    'israel': 'IL',
    'latvia': 'LV',
    'латвія': 'LV',
    'малайзія': 'MY',
    'malaysia': 'MY',
    'netherlands': 'NL',
    'нідерланди': 'NL',
    'poland': 'PL',
    'польща': 'PL',
    'slovakia': 'SK',
    'словаччина': 'SK',
    'словаччнина': 'SK',
    'spain': 'ES',
    'україна': 'UA',
    'угорщина': 'HU',
    'ukraine': 'UA',
    'france': 'FR',
    'франція': 'FR',
    'хорватія': 'HR',
    'чехія': 'CZ',
}


def _country_name(tournament):
    country = getattr(tournament, 'country', None)
    if not country:
        return ''
    return str(getattr(country, 'name', '') or '')


def _country_code(tournament):
    country = getattr(tournament, 'country', None)
    return str(getattr(country, 'code', '') or country or '')


def _localized_country_name(country_code):
    labels = COUNTRY_LABELS.get(country_code, {})
    language = 'uk' if (get_language() or 'uk').startswith('uk') else 'en'
    return labels.get(language) or labels.get('uk') or ''


def tournament_country_data(tournament):
    place_country_code = _infer_country_code_from_place(tournament.place)
    code = place_country_code or _country_code(tournament).upper()
    name = _localized_country_name(code) or _country_name(tournament)
    return {
        'code': code,
        'name': name,
        'inferred_from_place': bool(place_country_code),
    }


def _infer_country_code_from_place(place):
    for part in _place_parts(place):
        code = COUNTRY_ALIASES.get(part)
        if code:
            return code
    return ''


def _place_parts(place):
    normalized = str(place or '').lower()
    return [
        _clean_place_part(part)
        for part in normalized.split(',')
        if _clean_place_part(part)
    ]


def _clean_place_part(part):
    return _SPACES_RE.sub(' ', str(part or '').strip().lower())


def tournament_place_label(tournament, country_data):
    place = tournament.place or ''
    country_name = country_data['name']
    country_code = country_data['code']
    current_country = getattr(settings, 'CURRENT_COUNTRY', None)

    if country_data['inferred_from_place'] and len(_place_parts(place)) == 1:
        return country_name

    if _place_contains_country(place, country_code, country_name):
        return place

    if (
        is_foreign_tournament(tournament) and
        country_name and
        country_code != current_country
    ):
        return ', '.join(part for part in (place, country_name) if part)

    return place or country_name or '—'


def _place_contains_country(place, country_code, country_name):
    parts = _place_parts(place)
    if not parts:
        return False

    aliases = {alias for alias, code in COUNTRY_ALIASES.items() if code == country_code}
    for label in COUNTRY_LABELS.get(country_code, {}).values():
        aliases.add(_clean_place_part(label))

    return any(part in aliases for part in parts)


def is_foreign_tournament(tournament):
    if tournament.category == 'away':
        return True

    current_country = getattr(settings, 'CURRENT_COUNTRY', None)
    country_code = _country_code(tournament)
    return bool(country_code and current_country and country_code != current_country)
