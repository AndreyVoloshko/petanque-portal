import hashlib
from functools import lru_cache

from django.conf import settings
from django.contrib.staticfiles import finders


DIRECTORY_ROUTES = {'departments', 'arbiters', 'coaches', 'national_teams', 'sport_titles'}
PUBLIC_FORM_ROUTES = {
    'login', 'profile', 'register_player', 'register_team', 'edit_tournament_team',
    'manage_tournament_organizers', 'email_prompt', 'email_confirm',
    'password_reset', 'password_reset_done', 'password_reset_confirm', 'password_reset_complete',
}


@lru_cache(maxsize=None)
def _static_asset_version(static_path):
    asset_path = finders.find(static_path)
    if not asset_path:
        return getattr(settings, 'STATIC_ASSET_VERSION', 'local')

    with open(asset_path, 'rb') as asset:
        return hashlib.sha256(asset.read()).hexdigest()[:12]


def settings_context(request):
    route = request.resolver_match.url_name if request.resolver_match else ''
    return {
        "portal_ui": {
            "account_profile": route == "profile",
            "calendar": route == "tournaments_calendar",
            "club_directory": route == "clubs",
            "club_profile": route == "club",
            "player_profile": route == "player",
            "tournament_detail": route == "tournament",
            "tournament_badges": route in {"main_page", "tournaments", "tournament", "register_team", "edit_tournament_team", "player"},
            "team_registration": route in {"register_team", "edit_tournament_team"},
            "organizer_management": route == "manage_tournament_organizers",
            "player_registration": route == "register_player",
            "public_forms": route in PUBLIC_FORM_ROUTES,
            "home_page": route == "main_page",
            "directory": route in DIRECTORY_ROUTES,
            "documents": route == "documents",
            "athlete_card": route in DIRECTORY_ROUTES or route in {'main_page', 'club', 'tournament'},
            "rating_styles": route in {'clubs', 'player', 'tournament'},
        },
        "settings": settings,
        "federation_telegram_link": settings.FEDERATION_TELEGRAM_LINK,
        "static_asset_versions": {
            "directory_tabs": _static_asset_version("directory-tabs.js"),
            "documents": _static_asset_version("documents.js"),
            "form_date_picker": _static_asset_version("form-date-picker.js"),
            "header": _static_asset_version("header.js"),
            "home_carousel": _static_asset_version("home-carousel.js"),
            "list_navigation": _static_asset_version("list-navigation.js"),
            "portal_ui": _static_asset_version('portal-ui.js'),
            "player_lookup": _static_asset_version("player-lookup.js"),
            "player_registration": _static_asset_version("player-registration.js"),
        },
    }
