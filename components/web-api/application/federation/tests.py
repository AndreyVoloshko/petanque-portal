import csv
import datetime
import json
import re
from contextlib import nullcontext
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from django import forms as django_forms
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.contrib.admin.sites import AdminSite
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.http import HttpResponse
from django.middleware.locale import LocaleMiddleware
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import get_language, gettext as _, override
from PIL import Image

from federation.forms.player_form import PlayerForm
from federation.forms.registration_team_form import RegistrationTeamForm
from federation.forms.registration_player_form import RegistrationPlayerForm
from federation.admin_actions.tournament import recalculate_power
from federation.middleware import InitialLanguageMiddleware
from federation.models.email_confirmation import EmailConfirmation
from federation.models.city import City
from federation.models.club import Club
from federation.models.national_teams import National_team, PlayerNational_teamMembership
from federation.models.player import Player
from federation.models.season import Season
from federation.models.team import PlayerTeamMembership, Team
from federation.models.tournament import (
    ArbiterTeamTournamentAdminInline,
    ArbiterTournamentMembership,
    OrganizerTournamentMembership,
    OrganizerTournamentMembershipInline,
    TeamsTournamentMembershipInline,
    TeamTournamentMembership,
    Tournament,
)
from federation.services.season_snapshots import generate_season_rating_snapshot
from federation.storage import StaticStorage
from federation.templatetags.app_filters import (
    licence_number,
    team_power_badge,
    tournament_audience_tag_class,
    tournament_field,
    tournament_power_badge,
    tournament_power_class,
    tournament_registration,
)
from federation.utils.tournament_names import (
    get_tournament_card_metadata,
    get_tournament_display_name,
    get_tournament_format_name,
    get_localized_tournament_format_name,
    tournament_display_name_matches,
)
from federation.views.login import _needs_email_prompt
from federation.views.tournaments import _tournament_status_key
from federation.validators import (
    validate_image_dimensions,
    validate_image_file_size,
    validate_image_format,
)


class TournamentDisplayNameTests(SimpleTestCase):
    def create_tournament(self, name, year=2026, players_min=1, players_max=1, tournament_format='swiko'):
        return Tournament(
            name=name,
            category='open',
            place='Київ',
            start_date=date(year, 5, 1),
            number_of_players_in_team_min=players_min,
            number_of_players_in_team_max=players_max,
            format=tournament_format,
        )

    def test_adds_year_and_single_player_format(self):
        tournament = self.create_tournament('Тупіт копит')

        self.assertEqual(
            tournament.get_display_name(),
            'Тупіт копит. 2026. Тет-а-тет',
        )
        self.assertEqual(tournament.name, 'Тупіт копит')

    def test_uses_team_size_format_names(self):
        doublets = self.create_tournament('Тупіт копит', players_min=2, players_max=2)
        triplets = self.create_tournament('Тупіт копит', players_min=3, players_max=4)
        clubs = self.create_tournament('Чемпіонат України', players_min=6, players_max=10)

        self.assertEqual(get_tournament_display_name(doublets), 'Тупіт копит. 2026. Дуплети')
        self.assertEqual(get_tournament_display_name(triplets), 'Тупіт копит. 2026. Триплети')
        self.assertEqual(get_tournament_display_name(clubs), 'Чемпіонат України. 2026. Клуби')

    def test_uses_shooting_format_before_team_size(self):
        tournament = self.create_tournament('Чемпіонат України (жінки, ІІІ ранг)', tournament_format='tir')

        self.assertEqual(
            get_tournament_display_name(tournament),
            'Чемпіонат України (жінки, ІІІ ранг). 2026. Тир',
        )

    def test_does_not_duplicate_existing_year_or_format(self):
        tournament = self.create_tournament(
            'Чемпіонат України 2026. Триплети',
            players_min=3,
            players_max=4,
        )

        self.assertEqual(
            get_tournament_display_name(tournament),
            'Чемпіонат України 2026. Триплети',
        )

    def test_detects_format_inside_parentheses_case_insensitively(self):
        tournament = self.create_tournament(
            'Всеукраїнські змагання "Каштани" (триплети)',
            players_min=3,
            players_max=4,
        )

        self.assertEqual(
            get_tournament_display_name(tournament),
            'Всеукраїнські змагання "Каштани" (триплети). 2026',
        )

    def test_detects_tete_a_tete_shorthand(self):
        tournament = self.create_tournament(
            'Чемпіонат України (молодь, юніори, юнаки) тети',
            players_min=1,
            players_max=1,
        )

        self.assertEqual(
            get_tournament_display_name(tournament),
            'Чемпіонат України (молодь, юніори, юнаки) тети. 2026',
        )

    def test_trims_trailing_dot_before_appending_parts(self):
        tournament = self.create_tournament('Тупіт копит. ', players_min=2, players_max=2)

        self.assertEqual(
            get_tournament_display_name(tournament),
            'Тупіт копит. 2026. Дуплети',
        )

    def test_handles_missing_year_or_format(self):
        without_year = SimpleNamespace(
            name='Тупіт копит',
            start_date=None,
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            format='swiko',
        )
        without_format = SimpleNamespace(
            name='Тупіт копит',
            start_date=date(2026, 5, 1),
            number_of_players_in_team_min=4,
            number_of_players_in_team_max=4,
            format='swiko',
        )

        self.assertEqual(get_tournament_display_name(without_year), 'Тупіт копит. Дуплети')
        self.assertEqual(get_tournament_display_name(without_format), 'Тупіт копит. 2026')

    def test_display_name_search_matches_computed_year_and_format(self):
        tournament = self.create_tournament('Тупіт копит', players_min=1, players_max=1)

        self.assertTrue(tournament_display_name_matches(tournament, '2026 тет'))
        self.assertTrue(tournament_display_name_matches(tournament, 'Тупіт копит'))
        self.assertFalse(tournament_display_name_matches(tournament, '2025 дуплети'))

    def test_card_metadata_separates_format_and_audience_from_parentheses(self):
        tournament = self.create_tournament(
            'Чемпіонат України (тир, жінки)',
            tournament_format='tir',
        )

        self.assertEqual(get_tournament_card_metadata(tournament), {
            'name': 'Чемпіонат України',
            'format': 'Тир',
            'format_source': 'Тир',
            'format_tags': ['Тир'],
            'audience_tags': ['Жінки'],
        })

    def test_card_metadata_separates_multiple_formats_and_audience_from_parentheses(self):
        tournament = self.create_tournament(
            'Чемпіонат світу (триплети, тир, чоловіки)',
            players_min=3,
            players_max=4,
            tournament_format='tir',
        )

        self.assertEqual(get_tournament_card_metadata(tournament), {
            'name': 'Чемпіонат світу',
            'format': 'Триплети',
            'format_source': 'Триплети',
            'format_tags': ['Триплети', 'Тир'],
            'audience_tags': ['Чоловіки'],
        })

    def test_card_metadata_separates_format_only_parentheses(self):
        tournament = self.create_tournament(
            'Всеукраїнські змагання "Паланок" (дуплети)',
            players_min=2,
            players_max=2,
        )

        self.assertEqual(get_tournament_card_metadata(tournament), {
            'name': 'Всеукраїнські змагання "Паланок"',
            'format': 'Дуплети',
            'format_source': 'Дуплети',
            'format_tags': ['Дуплети'],
            'audience_tags': [],
        })

    def test_card_metadata_handles_multiple_audience_tags_and_trailing_format(self):
        tournament = self.create_tournament(
            'Чемпіонат України (молодь, юніори, юнаки) тети',
            players_min=1,
            players_max=1,
        )

        self.assertEqual(get_tournament_card_metadata(tournament), {
            'name': 'Чемпіонат України',
            'format': 'Тет-а-тет',
            'format_source': 'Тет-а-тет',
            'format_tags': ['Тет-а-тет'],
            'audience_tags': ['Молодь', 'Юніори', 'Юнаки'],
        })

    def test_card_metadata_normalizes_super_melee_variants(self):
        tournament = self.create_tournament(
            'July Rose Cup (супермеле)',
            tournament_format='mele',
        )

        self.assertEqual(get_tournament_card_metadata(tournament)['name'], 'July Rose Cup')
        self.assertEqual(get_tournament_card_metadata(tournament)['format'], 'Супер-меле')

    def test_card_metadata_strips_legacy_year_format_and_gender_segments(self):
        tournament = self.create_tournament(
            'Чемпіонат України 2019. Тир. Жінки',
            year=2019,
            tournament_format='tir',
        )

        self.assertEqual(get_tournament_card_metadata(tournament), {
            'name': 'Чемпіонат України',
            'format': 'Тир',
            'format_source': 'Тир',
            'format_tags': ['Тир'],
            'audience_tags': ['Жінки'],
        })

    def test_card_metadata_keeps_unknown_parenthetical_details(self):
        tournament = self.create_tournament(
            'Кубок області (етап 1)',
            players_min=2,
            players_max=2,
        )

        self.assertEqual(get_tournament_card_metadata(tournament), {
            'name': 'Кубок області (етап 1)',
            'format': 'Дуплети',
            'format_source': 'Дуплети',
            'format_tags': ['Дуплети'],
            'audience_tags': [],
        })

    def test_format_names_are_localized(self):
        tournament = self.create_tournament('Тупіт копит', players_min=2, players_max=2)

        self.assertEqual(get_tournament_format_name(tournament), 'Дуплети')
        with override('en'):
            self.assertEqual(
                get_localized_tournament_format_name(get_tournament_format_name(tournament)),
                'Doubles',
            )

    def test_tournament_power_class_uses_local_db_distribution_buckets(self):
        self.assertEqual(tournament_power_class(0), 'tournament-power-none')
        self.assertEqual(tournament_power_class('1.4883'), 'tournament-power-1')
        self.assertEqual(tournament_power_class('1.4884'), 'tournament-power-2')
        self.assertEqual(tournament_power_class('29.0942'), 'tournament-power-8')
        self.assertEqual(tournament_power_class('29.0943'), 'tournament-power-9')
        self.assertEqual(tournament_power_class('39.9999'), 'tournament-power-9')
        self.assertEqual(tournament_power_class('40.0000'), 'tournament-power-10')

    def test_tournament_audience_tags_have_semantic_color_classes(self):
        self.assertEqual(tournament_audience_tag_class('Чоловіки'), 'tournament-card-tag-men')
        self.assertEqual(tournament_audience_tag_class('Жінки'), 'tournament-card-tag-women')
        self.assertEqual(tournament_audience_tag_class('Молодь'), 'tournament-card-tag-youth')
        self.assertEqual(tournament_audience_tag_class('Юніори'), 'tournament-card-tag-youth')
        self.assertEqual(tournament_audience_tag_class('Юнаки'), 'tournament-card-tag-youth')
        self.assertEqual(tournament_audience_tag_class('Ветерани'), '')

    def test_tournament_power_badge_uses_consistent_label_icon_and_class(self):
        tournament = self.create_tournament('Тупіт копит')
        tournament.power = '40.0000'

        with override('en'):
            badge = str(tournament_power_badge(tournament))

        self.assertIn('tournament-power-badge tournament-power-10', badge)
        self.assertIn('Tournament power affects how many rating points results are worth.', badge)
        self.assertIn('Tournament power', badge)
        self.assertNotIn('tournament-power-label', badge)
        self.assertIn('bi bi-star', badge)
        self.assertTrue('40.00' in badge or '40,00' in badge)

    def test_team_power_badge_uses_team_label_and_purple_class(self):
        with override('en'):
            badge = str(team_power_badge('3.2100'))

        self.assertIn('team-power-badge', badge)
        self.assertIn('Team power', badge)
        self.assertIn('Team power in this tournament is calculated', badge)
        self.assertNotIn('tournament-power-label', badge)
        self.assertIn('bi bi-star', badge)

    def test_tournament_field_uses_power_badge_for_power(self):
        tournament = self.create_tournament('Тупіт копит')
        tournament.power = '1.4884'

        field = tournament_field(tournament, 'power')

        self.assertIn(_('Competition power'), field)
        self.assertIn('tournament-power-badge tournament-power-2', field)
        self.assertIn('bi bi-star', field)

    def test_tournament_registration_uses_large_plus_icon(self):
        tournament = self.create_tournament('Тупіт копит')
        tournament.pk = 123
        tournament.date_registration_stop = timezone.now() + timedelta(days=1)

        registration = str(tournament_registration(tournament))

        self.assertIn('bi bi-plus-lg', registration)
        self.assertIn(_('Register'), registration)


class TeamCaptainSelectionTests(TestCase):
    def create_player(self, username):
        user = User.objects.create_user(username=username)

        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def assert_team_capitan(self, team, player):
        self.assertEqual(team.get_capitan(), player)
        self.assertEqual(PlayerTeamMembership.objects.filter(team=team, is_capitan=True).count(), 1)

    def test_same_pair_can_register_again_with_different_capitan(self):
        first_player = self.create_player('first')
        second_player = self.create_player('second')

        first_team = Team.get_or_create_for_players([first_player.pk, second_player.pk])
        second_team = Team.get_or_create_for_players([second_player.pk, first_player.pk])

        self.assertNotEqual(first_team.pk, second_team.pk)
        self.assert_team_capitan(first_team, first_player)
        self.assert_team_capitan(second_team, second_player)

    def test_same_triple_can_register_again_with_different_capitan(self):
        first_player = self.create_player('first')
        second_player = self.create_player('second')
        third_player = self.create_player('third')

        first_team = Team.get_or_create_for_players([first_player.pk, second_player.pk, third_player.pk])
        second_team = Team.get_or_create_for_players([third_player.pk, second_player.pk, first_player.pk])
        same_second_team = Team.get_or_create_for_players([third_player.pk, first_player.pk, second_player.pk])

        self.assertNotEqual(first_team.pk, second_team.pk)
        self.assertEqual(second_team.pk, same_second_team.pk)
        self.assert_team_capitan(first_team, first_player)
        self.assert_team_capitan(second_team, third_player)

    def test_legacy_team_without_capitan_gets_current_registration_capitan(self):
        first_player = self.create_player('first')
        second_player = self.create_player('second')
        legacy_team = Team.objects.create()
        PlayerTeamMembership.objects.create(team=legacy_team, player=first_player)
        PlayerTeamMembership.objects.create(team=legacy_team, player=second_player)

        team = Team.get_or_create_for_players([second_player.pk, first_player.pk])

        self.assertEqual(team.pk, legacy_team.pk)
        self.assert_team_capitan(team, second_player)

    def test_team_without_explicit_capitan_has_display_fallback_to_first_registered_player(self):
        first_player = self.create_player('first')
        second_player = self.create_player('second')
        team = Team.objects.create()
        PlayerTeamMembership.objects.create(team=team, player=first_player)
        PlayerTeamMembership.objects.create(team=team, player=second_player)

        self.assertIsNone(team.get_capitan())
        self.assertEqual(team.get_display_capitan(), first_player)
        self.assertEqual(PlayerTeamMembership.objects.filter(team=team, is_capitan=True).count(), 0)

    def test_prefetched_team_without_explicit_capitan_has_display_fallback_to_first_registered_player(self):
        first_player = self.create_player('first')
        second_player = self.create_player('second')
        team = Team.objects.create()
        PlayerTeamMembership.objects.create(team=team, player=first_player)
        PlayerTeamMembership.objects.create(team=team, player=second_player)

        prefetched_team = Team.objects.prefetch_related(
            Prefetch(
                'playerteammembership_set',
                queryset=PlayerTeamMembership.objects.filter(is_capitan=True).select_related('player'),
                to_attr='captain_memberships',
            )
        ).get(pk=team.pk)

        self.assertIsNone(prefetched_team.get_capitan())
        self.assertEqual(prefetched_team.get_display_capitan(), first_player)
        self.assertEqual(PlayerTeamMembership.objects.filter(team=team, is_capitan=True).count(), 0)


class TeamTournamentMembershipCoachFieldTests(TestCase):
    def create_player(self, username):
        return Player.objects.create(
            user=User.objects.create_user(username=username),
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def create_tournament(self):
        return Tournament.objects.create(
            name='Coach Field Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            format='swiko',
        )

    def test_coach_defaults_to_none_and_can_be_set(self):
        coach = self.create_player('coach-field-coach')
        tournament = self.create_tournament()
        team = Team.objects.create(name='Coach Field Team')

        membership = TeamTournamentMembership.objects.create(tournament=tournament, team=team)
        self.assertIsNone(membership.coach)

        membership.coach = coach
        membership.save()
        membership.refresh_from_db()
        self.assertEqual(membership.coach, coach)

    def test_deleting_coach_player_clears_membership_instead_of_deleting_it(self):
        coach = self.create_player('coach-field-deleted-coach')
        tournament = self.create_tournament()
        team = Team.objects.create(name='Coach Field Team Two')
        membership = TeamTournamentMembership.objects.create(tournament=tournament, team=team, coach=coach)

        coach.delete()

        membership.refresh_from_db()
        self.assertIsNone(membership.coach)


class OrganizerTournamentMembershipTests(TestCase):
    def create_player(self, username):
        return Player.objects.create(
            user=User.objects.create_user(username=username),
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def create_tournament(self):
        return Tournament.objects.create(
            name='Organizer Membership Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            format='swiko',
        )

    def test_role_defaults_to_organizer(self):
        tournament = self.create_tournament()
        organizer = self.create_player('membership-default-role')

        membership = OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=organizer)

        self.assertEqual(membership.role, 'organizer')

    def test_duplicate_organizer_on_same_tournament_raises_integrity_error(self):
        tournament = self.create_tournament()
        organizer = self.create_player('membership-duplicate-organizer')
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=organizer)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=organizer)

    def test_deleting_organizer_player_deletes_the_membership(self):
        tournament = self.create_tournament()
        organizer = self.create_player('membership-deleted-organizer')
        membership = OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=organizer)

        organizer.delete()

        self.assertFalse(OrganizerTournamentMembership.objects.filter(pk=membership.pk).exists())

    def test_co_organizer_membership_does_not_grant_tournament_admin_access(self):
        tournament = self.create_tournament()
        co_organizer = self.create_player('membership-permission-check')
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=co_organizer)

        self.assertFalse(tournament.is_user_has_admin_access_to_tournament(co_organizer.user))
        self.assertTrue(tournament.can_manage_team_registrations(co_organizer.user))

    def test_main_organizer_can_assign_and_revoke_access(self):
        tournament = self.create_tournament()
        main = self.create_player('main-organizer')
        organizer = self.create_player('assigned-organizer')
        tournament.main_organizer = main
        tournament.save(update_fields=['main_organizer'])
        url = reverse('manage_tournament_organizers', args=[tournament.pk])

        self.client.force_login(main.user)
        self.assertContains(self.client.get(url), 'name="organizer"')
        self.assertRedirects(self.client.post(url, {'organizer': organizer.pk}), url)
        self.assertRedirects(self.client.post(url, {'organizer': organizer.pk}), url)
        membership = tournament.organizertournamentmembership_set.get()
        self.assertEqual(membership.organizer, organizer)

        self.client.force_login(organizer.user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {'remove_organizer_id': membership.pk}).status_code, 403)
        self.assertTrue(tournament.can_manage_team_registrations(organizer.user))
        self.assertFalse(self.create_tournament().can_manage_team_registrations(organizer.user))

        self.client.force_login(main.user)
        self.assertRedirects(self.client.post(url, {'remove_organizer_id': membership.pk}), url)
        self.assertFalse(tournament.can_manage_team_registrations(organizer.user))

    def test_both_roles_can_register_edit_and_remove_teams_after_public_deadline(self):
        tournament = self.create_tournament()
        main = self.create_player('team-lead')
        organizer = self.create_player('team-organizer')
        first = self.create_player('registered')
        replacement = self.create_player('replacement')
        tournament.main_organizer = main
        tournament.save(update_fields=['main_organizer'])
        tournament.organizertournamentmembership_set.create(organizer=organizer)
        detail_url = reverse('tournament', args=[tournament.pk])
        register_url = reverse('register_team', args=[tournament.pk])

        for actor in (main, organizer):
            with self.subTest(actor=actor):
                self.client.force_login(actor.user)
                self.assertContains(self.client.get(detail_url), f'href="{register_url}"')
                self.assertRedirects(self.client.post(register_url, {'players[1]': first.pk}), detail_url)
                membership = tournament.teamtournamentmembership_set.get()
                original_team = membership.team
                original_date = membership.date_registration
                membership.place_min = 2
                membership.save(update_fields=['place_min'])
                edit_url = reverse('edit_tournament_team', args=[tournament.pk, membership.pk])
                self.assertContains(self.client.get(detail_url), f'href="{edit_url}"')
                edit = self.client.get(edit_url)
                self.assertEqual(edit.context['team_registration_form'].initial['players[1]'], first.pk)

                response = self.client.post(edit_url, {'players[1]': replacement.pk, 'coach': first.pk})
                self.assertRedirects(response, detail_url)
                membership.refresh_from_db()
                self.assertEqual(membership.date_registration, original_date)
                self.assertEqual(membership.place_min, 2)
                self.assertEqual(membership.team.get_capitan(), replacement)
                self.assertEqual(membership.coach, first)
                self.assertEqual(original_team.get_capitan(), first)

                self.assertRedirects(self.client.post(detail_url, {'delete_team_id': membership.pk}), detail_url)
                self.assertFalse(tournament.teamtournamentmembership_set.exists())

    def test_team_mutations_are_scoped_to_the_requested_tournament(self):
        tournament = self.create_tournament()
        other = self.create_tournament()
        organizer = self.create_player('scoped-organizer')
        athlete = self.create_player('scoped-athlete')
        tournament.organizertournamentmembership_set.create(organizer=organizer)
        team = Team.get_or_create_for_players([athlete.pk])
        own = tournament.teamtournamentmembership_set.create(team=team)
        other_registration = other.teamtournamentmembership_set.create(team=team)
        detail_url = reverse('tournament', args=[tournament.pk])
        edit_url = reverse('edit_tournament_team', args=[tournament.pk, other_registration.pk])
        self.client.force_login(organizer.user)

        self.assertEqual(self.client.post(edit_url, {'players[1]': athlete.pk}).status_code, 404)
        self.assertEqual(self.client.post(detail_url, {'delete_team_id': other_registration.pk}).status_code, 404)
        changes = [
            {'name': f'{own.pk}-min', 'value': '1'},
            {'name': f'{other_registration.pk}-min', 'value': '2'},
        ]
        self.assertEqual(self.client.post(detail_url, {'teams': json.dumps(changes)}).status_code, 404)
        own.refresh_from_db()
        other_registration.refresh_from_db()
        self.assertEqual(own.place_min, 0)
        self.assertEqual(other_registration.place_min, 0)
        self.assertRedirects(self.client.post(detail_url, {'teams': json.dumps(changes[:1])}), detail_url)
        own.refresh_from_db()
        self.assertEqual(own.place_min, 1)

    def test_organizer_cannot_edit_processed_registrations(self):
        tournament = self.create_tournament()
        organizer = self.create_player('processed-organizer')
        athlete = self.create_player('processed-athlete')
        tournament.organizertournamentmembership_set.create(organizer=organizer)
        tournament.is_processing_finished = True
        tournament.save(update_fields=['is_processing_finished'])
        membership = tournament.teamtournamentmembership_set.create(
            team=Team.get_or_create_for_players([athlete.pk]),
        )
        self.client.force_login(organizer.user)
        detail_url = reverse('tournament', args=[tournament.pk])
        edit_url = reverse('edit_tournament_team', args=[tournament.pk, membership.pk])

        self.assertNotContains(self.client.get(detail_url), f'href="{edit_url}"')
        self.assertEqual(self.client.post(edit_url, {'players[1]': athlete.pk}).status_code, 403)
        self.assertEqual(self.client.post(detail_url, {'delete_team_id': membership.pk}).status_code, 403)


class SeasonSnapshotGenerationTests(TestCase):
    def create_player(self, username, gender='M', with_club=True):
        club = None
        if with_club:
            club = Club.objects.create(
                name=f'{username.title()} Club',
                short_name=username.upper(),
                address='Kyiv',
            )
        user = User.objects.create_user(username=username)

        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender=gender,
            current_club=club,
            is_licence_active=True,
            licence_number=username,
        )

    def create_tournament_membership(
        self,
        player,
        year,
        points,
        is_goes_to_rating=True,
        is_b_tournament=False,
        is_ukrainian_league=False,
    ):
        team = Team.objects.create()
        PlayerTeamMembership.objects.create(team=team, player=player)
        tournament = Tournament.objects.create(
            name=f'Season Cup {year}',
            category='open',
            place='Kyiv',
            start_date=date(year, 5, 1),
            format='swiko',
            is_processing_finished=True,
            is_goes_to_rating=is_goes_to_rating,
            is_b_tournament=is_b_tournament,
            is_ukrainian_league=is_ukrainian_league,
        )

        return TeamTournamentMembership.objects.create(
            tournament=tournament,
            team=team,
            rating_points=points,
        )

    def test_generates_snapshot_rows_from_processed_tournament_memberships(self):
        player = self.create_player('snapshot-player')
        inactive_player = self.create_player('inactive-snapshot-player')
        zero_points_player = self.create_player('zero-points-snapshot-player')
        self.create_tournament_membership(
            player,
            2024,
            Decimal('12.5000'),
            is_b_tournament=True,
            is_ukrainian_league=True,
        )
        self.create_tournament_membership(player, 2025, Decimal('99.0000'))
        self.create_tournament_membership(zero_points_player, 2024, Decimal('0.0000'))

        result = generate_season_rating_snapshot(2024)

        season = Season.objects.get(year=2024, player=player)
        self.assertEqual(result.created, 1)
        self.assertEqual(result.updated, 0)
        self.assertEqual(season.club, player.current_club)
        self.assertEqual(season.rating, Decimal('12.5000'))
        self.assertEqual(season.rating_b, Decimal('12.5000'))
        self.assertEqual(season.rating_liga, Decimal('12.5000'))
        player.refresh_from_db()
        self.assertEqual(player.current_rating, Decimal('0.0000'))
        self.assertFalse(Season.objects.filter(year=2024, player=inactive_player).exists())
        self.assertFalse(Season.objects.filter(year=2024, player=zero_points_player).exists())

    def test_snapshot_skips_players_without_current_club(self):
        player = self.create_player('foreign-player', with_club=False)
        self.create_tournament_membership(player, 2024, Decimal('12.5000'))

        result = generate_season_rating_snapshot(2024)

        self.assertEqual(result.created, 0)
        self.assertEqual(result.players_considered, 0)
        self.assertFalse(Season.objects.filter(year=2024, player=player).exists())

    def test_rerun_skips_existing_rows_unless_replace_is_requested(self):
        player = self.create_player('rerun-player')
        self.create_tournament_membership(player, 2024, Decimal('20.0000'))
        Season.objects.create(
            year=2024,
            player=player,
            club=player.current_club,
            rating=Decimal('1.0000'),
        )

        skipped_result = generate_season_rating_snapshot(2024)
        season = Season.objects.get(year=2024, player=player)
        self.assertEqual(skipped_result.created, 0)
        self.assertEqual(skipped_result.updated, 0)
        self.assertEqual(skipped_result.skipped, 1)
        self.assertEqual(season.rating, Decimal('1.0000'))

        replaced_result = generate_season_rating_snapshot(2024, replace=True)
        season.refresh_from_db()
        self.assertEqual(replaced_result.created, 0)
        self.assertEqual(replaced_result.updated, 1)
        self.assertEqual(season.rating, Decimal('20.0000'))

    def test_replace_removes_stale_rows_without_season_results(self):
        player_with_results = self.create_player('replace-result-player')
        stale_player = self.create_player('stale-player')
        self.create_tournament_membership(player_with_results, 2024, Decimal('15.0000'))
        Season.objects.create(
            year=2024,
            player=stale_player,
            club=stale_player.current_club,
            rating=Decimal('0.0000'),
        )

        result = generate_season_rating_snapshot(2024, replace=True)

        self.assertEqual(result.deleted, 1)
        self.assertTrue(Season.objects.filter(year=2024, player=player_with_results).exists())
        self.assertFalse(Season.objects.filter(year=2024, player=stale_player).exists())

    def test_replace_removes_rows_when_year_has_no_qualifying_results(self):
        stale_player = self.create_player('empty-year-stale-player')
        Season.objects.create(
            year=2024,
            player=stale_player,
            club=stale_player.current_club,
            rating=Decimal('10.0000'),
        )

        result = generate_season_rating_snapshot(2024, replace=True)

        self.assertEqual(result.deleted, 1)
        self.assertFalse(Season.objects.filter(year=2024).exists())

    def test_season_page_uses_unique_display_ranks(self):
        first_player = self.create_player('first-tied-player')
        second_player = self.create_player('second-tied-player')
        Season.objects.create(year=2024, player=first_player, club=first_player.current_club, rating=Decimal('10.0000'))
        Season.objects.create(year=2024, player=second_player, club=second_player.current_club, rating=Decimal('10.0000'))

        response = self.client.get('/seasons/2024')

        self.assertEqual(response.status_code, 200)
        ranks = re.findall(r'<span class="players-rank-value">(\d+)</span>', response.content.decode())
        self.assertEqual(ranks[:2], ['1', '2'])

    def test_season_page_preserves_full_ranking_places_when_filtered(self):
        for index in range(6):
            player = self.create_player('higher-ranked-{}'.format(index))
            Season.objects.create(
                year=2024,
                player=player,
                club=player.current_club,
                rating=Decimal(100 - index),
            )
        first_woman = self.create_player('first-woman', gender='F')
        second_woman = self.create_player('second-woman', gender='F')
        Season.objects.create(year=2024, player=first_woman, club=first_woman.current_club, rating=Decimal('50.0000'))
        Season.objects.create(year=2024, player=second_woman, club=second_woman.current_club, rating=Decimal('40.0000'))

        response = self.client.get('/seasons/2024', {'sex': 'F'})

        self.assertEqual(response.status_code, 200)
        ranks = re.findall(r'<span class="players-rank-value">(\d+)</span>', response.content.decode())
        self.assertEqual(ranks[:2], ['7', '8'])

    def test_season_page_excludes_players_without_club(self):
        club_player = self.create_player('club-player')
        no_club_player = self.create_player('no-club-player', with_club=False)
        Season.objects.create(year=2024, player=club_player, club=club_player.current_club, rating=Decimal('10.0000'))
        Season.objects.create(year=2024, player=no_club_player, club=None, rating=Decimal('100.0000'))

        response = self.client.get('/seasons/2024')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, club_player.get_name())
        self.assertNotContains(response, no_club_player.get_name())
        ranks = re.findall(r'<span class="players-rank-value">(\d+)</span>', response.content.decode())
        self.assertEqual(ranks[:1], ['1'])

    def test_season_page_shows_club_logo_in_table(self):
        player = self.create_player('season-logo-player')
        player.current_club.logo = 'clubs/season-kpc.png'
        player.current_club.short_name = 'KPC'
        player.current_club.save()
        Season.objects.create(year=2024, player=player, club=player.current_club, rating=Decimal('10.0000'))

        response = self.client.get('/seasons/2024')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<img class="players-club-logo"')
        self.assertContains(response, 'media/clubs/season-kpc.png" alt=""')

    def test_year_tabs_preserve_active_filters(self):
        player = self.create_player('filtered-player')
        Season.objects.create(year=2024, player=player, club=player.current_club, rating=Decimal('10.0000'))
        Season.objects.create(year=2025, player=player, club=player.current_club, rating=Decimal('20.0000'))

        response = self.client.get('/seasons/2025', {
            'q': 'filtered',
            'club': player.current_club.short_name,
            'age': 'SEN',
            'sex': 'M',
            'per_page': '25',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            '/seasons/2024?q=filtered&amp;club=FILTERED-PLAYER&amp;age=SEN&amp;sex=M&amp;per_page=25',
        )


class PlayerRatingWindowTests(TestCase):
    def create_player(self, username):
        club = Club.objects.create(
            name=f'{username.title()} Club',
            short_name=username.upper(),
            address='Kyiv',
        )
        user = User.objects.create_user(username=username)

        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
            current_club=club,
            is_licence_active=True,
            licence_number=username,
        )

    def create_tournament_membership(self, player, start_date, points):
        team = Team.objects.create()
        PlayerTeamMembership.objects.create(team=team, player=player)
        tournament = Tournament.objects.create(
            name='Rating Window Cup',
            category='open',
            place='Kyiv',
            start_date=start_date,
            format='swiko',
            is_processing_finished=True,
            is_goes_to_rating=True,
        )

        return TeamTournamentMembership.objects.create(
            tournament=tournament,
            team=team,
            rating_points=points,
        )

    def test_recalculate_ratings_counts_tournament_362_days_old(self):
        # 362 days before 2026-01-15 is still within the last calendar year
        # (12 months back is 2025-01-15), even though it's more than the
        # buggy "30 * 12 = 360 day" window.
        player = self.create_player('window-player')
        self.create_tournament_membership(player, date(2025, 1, 18), Decimal('42.0000'))

        with patch('federation.models.player.datetime') as mock_datetime:
            mock_datetime.today.return_value = datetime.datetime(2026, 1, 15)
            player.recalculate_ratings()

        player.refresh_from_db()
        self.assertEqual(player.current_rating, Decimal('42.0000'))


class PlayerProfileFormTests(TestCase):
    def test_profile_form_layout_renders_every_bound_field(self):
        user = self.create_player_with_insurance('layout-profile-player')
        self.client.force_login(user)
        self.client.cookies['django_language'] = 'en'

        response = self.client.get('/profile/')
        profile_form = response.context['profile_form']
        registration = self.client.get('/register/player/').context['player_registration_form']

        self.assertContains(response, 'public-form-panel')
        self.assertContains(response, 'form-date-picker.js')
        self.assertNotContains(response, 'style-v2.css')
        for field in profile_form:
            self.assertContains(response, f'name="{field.html_name}"', count=1)
        self.assertEqual(profile_form.fields['country'].choices, registration.fields['country'].choices)

    def create_player_with_insurance(self, username, insurance_expiration_date=None):
        user = User.objects.create_user(username=username, password='Pass1234!')
        Player.objects.create(
            user=user,
            name='Badge',
            surname=username.title(),
            birth_date=date(1990, 1, 1),
            gender='M',
            country='UA',
            insurance_expiration_date=insurance_expiration_date,
        )
        return user

    def test_profile_page_shows_valid_insurance_badge(self):
        valid_until = timezone.localdate() + timedelta(days=30)
        self.create_player_with_insurance('badge-valid-player', valid_until)
        self.client.login(username='badge-valid-player', password='Pass1234!')
        self.client.cookies['django_language'] = 'en'

        response = self.client.get('/profile/')

        self.assertContains(response, 'Insurance valid until')
        self.assertContains(response, valid_until.strftime('%d.%m.%Y'))
        self.assertContains(response, 'text-success')

    def test_profile_page_shows_expired_insurance_badge(self):
        expired_on = timezone.localdate() - timedelta(days=5)
        self.create_player_with_insurance('badge-expired-player', expired_on)
        self.client.login(username='badge-expired-player', password='Pass1234!')
        self.client.cookies['django_language'] = 'en'

        response = self.client.get('/profile/')

        self.assertContains(response, 'Insurance expired')
        self.assertContains(response, expired_on.strftime('%d.%m.%Y'))
        self.assertContains(response, 'text-danger')

    def test_profile_page_shows_no_insurance_badge_when_blank(self):
        self.create_player_with_insurance('badge-none-player')
        self.client.login(username='badge-none-player', password='Pass1234!')
        self.client.cookies['django_language'] = 'en'

        response = self.client.get('/profile/')

        self.assertContains(response, 'No insurance on file')
        self.assertContains(response, 'text-muted')

    def test_profile_page_ignores_posted_insurance_expiration_date(self):
        old_date = timezone.localdate() + timedelta(days=30)
        user = self.create_player_with_insurance('badge-readonly-player', old_date)
        self.client.login(username='badge-readonly-player', password='Pass1234!')
        attempted_date = timezone.localdate() + timedelta(days=90)

        response = self.client.post('/profile/', {
            'name': 'Badge',
            'surname': 'Readonlyplayer',
            'second_name': '',
            'birth_date': '1990-01-01',
            'current_club': '',
            'country': 'UA',
            'gender': 'M',
            'facebook': '',
            'twitter': '',
            'instagram': '',
            'website': '',
            'email': user.email,
            'insurance_expiration_date': attempted_date.strftime('%Y-%m-%d'),
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Player.objects.get(user=user).insurance_expiration_date, old_date)
        self.assertContains(response, old_date.strftime('%d.%m.%Y'))
        self.assertNotContains(response, attempted_date.strftime('%d.%m.%Y'))

    def test_profile_page_shows_localized_insurance_badge_in_ukrainian(self):
        valid_until = timezone.localdate() + timedelta(days=30)
        self.create_player_with_insurance('badge-uk-player', valid_until)
        self.client.login(username='badge-uk-player', password='Pass1234!')
        self.client.cookies['django_language'] = 'uk'

        response = self.client.get('/profile/')

        self.assertContains(response, 'Страхування дійсне до')


class PlayerLicenseListTests(TestCase):
    def create_player(self, username, is_licence_active=True, licence_number_value=None, current_club=None):
        user = User.objects.create_user(username=username)

        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
            is_licence_active=is_licence_active,
            licence_number=licence_number_value,
            current_club=current_club,
        )

    def test_actual_players_list_requires_active_license_number(self):
        licensed = self.create_player('licensed', licence_number_value='00001')
        self.create_player('missing-number', licence_number_value=None)
        self.create_player('blank-number', licence_number_value='')
        self.create_player('inactive', is_licence_active=False, licence_number_value='00002')

        self.assertEqual(list(Player.get_actual_players_list()), [licensed])

    def test_licence_number_badge_treats_missing_number_as_no_license(self):
        player = self.create_player('missing-number', licence_number_value=None)

        with override('en'):
            badge = str(licence_number(player))

        self.assertIn('No license', badge)
        self.assertIn('bg-danger', badge)

    def test_players_page_shows_no_license_for_inactive_player_with_old_number(self):
        player = self.create_player(
            'inactive-license-player',
            is_licence_active=False,
            licence_number_value='LEGACY-0002',
        )

        with override('uk'):
            response = self.client.get('/players/', {'q': player.surname})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, player.get_name())
        self.assertContains(response, 'Без ліцензії')
        self.assertNotContains(response, 'LEGACY-0002')

    def test_profile_form_save_preserves_non_profile_fields(self):
        player = self.create_player('licensed-profile', licence_number_value='00001')
        valid_until = timezone.localdate() + timedelta(days=30)
        player.prefred_position = 'point'
        player.insurance_expiration_date = valid_until
        player.save()
        form = PlayerForm(data={
            'name': player.name,
            'surname': player.surname,
            'second_name': '',
            'birth_date': '1990-01-01',
            'current_club': '',
            'country': 'UA',
            'gender': player.gender,
            'facebook': '',
            'twitter': '',
            'instagram': '',
            'website': '',
            'email': 'licensed-profile@example.com',
        }, instance=player)

        self.assertNotIn('licence_number', form.fields)
        self.assertNotIn('prefred_position', form.fields)
        self.assertNotIn('insurance_expiration_date', form.fields)
        self.assertTrue(form.is_valid(), form.errors)

        form.save()
        player.refresh_from_db()

        self.assertEqual(player.licence_number, '00001')
        self.assertTrue(player.is_licence_active)
        self.assertEqual(player.prefred_position, 'point')
        self.assertEqual(player.insurance_expiration_date, valid_until)

    def test_licensed_players_page_uses_server_pagination(self):
        for index in range(55):
            self.create_player('licensed-{}'.format(index), licence_number_value='{:05d}'.format(index))
        self.create_player('missing-number', licence_number_value=None)

        response = self.client.get('/players/licence')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_size'], 50)
        self.assertEqual(response.context['page_obj'].paginator.count, 55)
        self.assertEqual(len(response.context['players']), 50)
        self.assertNotContains(response, 'players-license-badge-missing')

    def test_licensed_players_page_preserves_explicit_page_size_on_phones(self):
        for index in range(55):
            self.create_player(f'licensed-{index}', licence_number_value=f'{index:05d}')

        response = self.client.get('/players/licence', HTTP_SEC_CH_UA_MOBILE='?1')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['players']), 25)
        self.assertIn('Sec-CH-UA-Mobile', response.headers['Vary'])
        self.assertContains(response, 'href="/players/licence?page=2#rating-results"')

        response = self.client.get(
            '/players/licence',
            {'per_page': '50'},
            HTTP_USER_AGENT='Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X)',
        )

        self.assertEqual(len(response.context['players']), 50)
        self.assertContains(response, 'href="/players/licence?per_page=50&amp;page=2#rating-results"')

    def test_licensed_players_page_shows_club_logo_in_table(self):
        club = Club.objects.create(
            name='Kyiv Petanque Club',
            short_name='KPC',
            address='Kyiv',
            logo='clubs/kpc.png',
        )
        self.create_player('club-player', licence_number_value='00001', current_club=club)

        response = self.client.get('/players/licence')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<img class="players-club-logo"')
        self.assertContains(response, 'media/clubs/kpc.png" alt=""')


class ClubListingPageTests(TestCase):
    def test_filter_form_has_reset_button_that_clears_query_params(self):
        response = self.client.get('/clubs/', {
            'q': 'Kyiv',
            'city': 'Kyiv',
            'year': '2024',
            'sort': 'name',
            'per_page': '50',
        })

        self.assertEqual(response.status_code, 200)
        self.assertRegex(
            response.content.decode(),
            r'<a\b[^>]*href="/clubs/\?per_page=50"[^>]*>\s*(?:<i[^>]*></i>)?\s*Скинути фільтри\s*</a>',
        )


class ClubDetailPageTests(TestCase):
    def create_club(self, name='Kyiv Petanque Club', short_name='KPC'):
        return Club.objects.create(
            name=name,
            short_name=short_name,
            address='Kyiv',
        )

    def create_player(
        self,
        username,
        club,
        rating='0.0000',
        is_licence_active=True,
        licence_number=None,
    ):
        user = User.objects.create_user(username=username)
        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
            current_club=club,
            current_rating=Decimal(rating),
            current_power=Decimal('1.0000'),
            is_licence_active=is_licence_active,
            licence_number=licence_number if licence_number is not None else username,
        )

    def test_club_page_shows_all_members_but_rates_only_ranked_players(self):
        club = self.create_club()
        other_club = self.create_club(name='Lviv Petanque Club', short_name='LPC')
        active_player = self.create_player('active-player', club=club, rating='10.0000', licence_number='00001')
        inactive_player = self.create_player(
            'inactive-former-player',
            club=club,
            rating='50.0000',
            is_licence_active=False,
            licence_number='00002',
        )
        active_without_license = self.create_player(
            'active-without-license',
            club=club,
            rating='40.0000',
            licence_number='',
        )
        other_club_player = self.create_player(
            'other-club-player',
            club=other_club,
            rating='25.0000',
            licence_number='00003',
        )

        response = self.client.get(f'/club/{club.pk}')
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['players'].count(), 3)
        self.assertEqual(
            set(response.context['players'].values_list('pk', flat=True)),
            {active_player.pk, inactive_player.pk, active_without_license.pk},
        )
        self.assertEqual(response.context['club_stats']['players_count'], 3)
        self.assertEqual(response.context['club_stats']['total_rating'], Decimal('10.0000'))
        self.assertEqual(response.context['club_stats']['average_rating'], Decimal('10.0000'))
        self.assertContains(response, active_player.get_name())
        self.assertContains(response, inactive_player.get_name())
        self.assertContains(response, active_without_license.get_name())
        self.assertNotContains(response, other_club_player.get_name())

        active_card = re.search(
            rf'<a class="card athlete-card[^"]*" href="/player/{active_player.pk}".*?</a>',
            content,
            re.S,
        )
        inactive_card = re.search(
            rf'<a class="card athlete-card[^"]*" href="/player/{inactive_player.pk}".*?</a>',
            content,
            re.S,
        )
        unlicensed_card = re.search(
            rf'<a class="card athlete-card[^"]*" href="/player/{active_without_license.pk}".*?</a>',
            content,
            re.S,
        )

        self.assertIsNotNone(active_card)
        self.assertIsNotNone(inactive_card)
        self.assertIsNotNone(unlicensed_card)
        self.assertIn('athlete-card-rank', active_card.group(0))
        self.assertNotIn('athlete-card-rank', inactive_card.group(0))
        self.assertNotIn('athlete-card-rank', unlicensed_card.group(0))
        self.assertIn('<span class="athlete-chip-value">00001</span>', active_card.group(0))
        self.assertIn('<span class="athlete-chip-value">---</span>', inactive_card.group(0))
        self.assertIn('<span class="athlete-chip-value">---</span>', unlicensed_card.group(0))

    def test_clubs_page_counts_all_members_but_rates_only_ranked_players(self):
        club = self.create_club()
        self.create_player('active-player', club=club, rating='10.0000', licence_number='00001')
        self.create_player('inactive-former-player', club=club, rating='50.0000', is_licence_active=False, licence_number='00002')
        self.create_player('active-without-license', club=club, rating='40.0000', licence_number='')

        response = self.client.get('/clubs/')

        self.assertEqual(response.status_code, 200)
        club_row = next(item for item in response.context['clubs'] if item.pk == club.pk)
        self.assertEqual(club_row.players_count, 3)
        self.assertEqual(club_row.total_rating, Decimal('10.0000'))


class ClubVisibilityTests(TestCase):
    def create_club(self, name='Visible Club', short_name='VIS', is_active=True):
        return Club.objects.create(name=name, short_name=short_name, address='Kyiv', is_active=is_active)

    def test_hidden_club_is_excluded_from_public_listing(self):
        visible = self.create_club(name='Visible Club', short_name='VIS')
        hidden = self.create_club(name='Hidden Club', short_name='HID', is_active=False)

        response = self.client.get('/clubs/')

        self.assertContains(response, visible.name)
        self.assertNotContains(response, hidden.name)

    def test_hidden_club_detail_page_404s_for_anonymous_visitor(self):
        hidden = self.create_club(name='Hidden Club', short_name='HID', is_active=False)

        response = self.client.get('/club/{}'.format(hidden.pk))

        self.assertEqual(response.status_code, 404)

    def test_hidden_club_detail_page_is_visible_to_staff(self):
        hidden = self.create_club(name='Hidden Club', short_name='HID', is_active=False)
        self.client.force_login(User.objects.create_user(username='club-preview-staff', is_staff=True))

        response = self.client.get('/club/{}'.format(hidden.pk))

        self.assertEqual(response.status_code, 200)

    def test_hidden_club_is_excluded_from_search_autocomplete(self):
        hidden = self.create_club(name='Hidden Search Club', short_name='HSC', is_active=False)

        response = self.client.get('/api/players_clubs_and_tournaments/list/', {'typedText': 'Hidden Search'})

        self.assertNotContains(response, hidden.name)


class ClubAdminDeletionTests(TestCase):
    def create_club(self, name='Kyiv Petanque Club', short_name='KPC'):
        return Club.objects.create(name=name, short_name=short_name, address='Kyiv')

    def create_admin(self, username='club-delete-admin'):
        return User.objects.create_superuser(
            username=username,
            email='{}@example.com'.format(username),
            password='AdminPass123!',
        )

    def test_club_admin_has_delete_permission_disabled(self):
        club_admin = admin.site._registry[Club]
        request = RequestFactory().get('/admin/federation/club/')
        request.user = self.create_admin()

        self.assertFalse(club_admin.has_delete_permission(request))

    def test_deleting_club_instance_raises(self):
        club = self.create_club()

        with self.assertRaises(PermissionError):
            club.delete()

        self.assertTrue(Club.objects.filter(pk=club.pk).exists())

    def test_club_delete_view_is_forbidden_for_superuser(self):
        club = self.create_club()
        self.client.force_login(self.create_admin())

        response = self.client.post('/admin/federation/club/{}/delete/'.format(club.pk))

        self.assertEqual(response.status_code, 403)
        self.assertTrue(Club.objects.filter(pk=club.pk).exists())

    def test_club_changelist_does_not_offer_bulk_delete(self):
        self.create_club()
        self.client.force_login(self.create_admin())

        response = self.client.get('/admin/federation/club/')

        self.assertNotContains(response, 'value="delete_selected"')

    def test_player_change_form_has_no_delete_icon_for_club_field(self):
        club = self.create_club()
        player = Player.objects.create(
            user=User.objects.create_user(username='club-widget-player'),
            name='Test',
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
            current_club=club,
        )
        self.client.force_login(self.create_admin())

        response = self.client.get('/admin/federation/player/{}/change/'.format(player.pk))

        self.assertContains(response, 'change_id_current_club')
        self.assertNotContains(response, 'delete_id_current_club')


class RestrictedRelatedWidgetAdminMixinTests(TestCase):
    def create_admin(self, username='restricted-widget-admin'):
        return User.objects.create_superuser(
            username=username,
            email='{}@example.com'.format(username),
            password='AdminPass123!',
        )

    def test_club_change_form_hides_add_and_delete_icons_for_related_fields(self):
        city = City.objects.create(name='Kyiv', country='UA')
        president = Player.objects.create(
            user=User.objects.create_user(username='club-president'),
            name='President',
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )
        club = Club.objects.create(
            name='Kyiv Petanque Club',
            short_name='KPC',
            address='Kyiv',
            city=city,
            president=president,
        )
        self.client.force_login(self.create_admin())

        response = self.client.get('/admin/federation/club/{}/change/'.format(club.pk))
        content = response.content.decode()

        self.assertContains(response, 'change_id_city')
        self.assertContains(response, 'view_id_city')
        self.assertNotIn('add_id_city', content)
        self.assertNotIn('delete_id_city', content)

        self.assertContains(response, 'change_id_president')
        self.assertContains(response, 'view_id_president')
        self.assertNotIn('add_id_president', content)
        self.assertNotIn('delete_id_president', content)

    def test_city_admin_still_allows_add_on_its_own_page(self):
        self.client.force_login(self.create_admin())

        response = self.client.get('/admin/federation/city/add/')

        self.assertEqual(response.status_code, 200)


class TeamTournamentMembershipCoachAdminTests(TestCase):
    def create_admin(self):
        return User.objects.create_superuser(
            username='team-coach-admin',
            email='team-coach-admin@example.com',
            password='AdminPass123!',
        )

    def test_coach_is_an_autocomplete_field_on_the_inline(self):
        self.assertIn('coach', TeamsTournamentMembershipInline.autocomplete_fields)

    def test_tournament_change_page_renders_coach_autocomplete_for_existing_team(self):
        tournament = Tournament.objects.create(
            name='Admin Coach Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            format='swiko',
        )
        team = Team.objects.create(name='Admin Coach Team')
        tournament.add_team(team)
        self.client.force_login(self.create_admin())

        response = self.client.get('/admin/federation/tournament/{}/change/'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="id_teamtournamentmembership_set-0-coach"')


class TournamentMainOrganizerAdminTests(SimpleTestCase):
    def setUp(self):
        self.tournament_admin = ArbiterTeamTournamentAdminInline(Tournament, admin.site)
        self.request = RequestFactory().post('/admin/federation/tournament/add/')
        self.request.user = User(is_staff=True, is_superuser=True)

    def test_creation_form_rejects_missing_main_organizer(self):
        form = self.tournament_admin.get_form(self.request)(data={})

        self.assertTrue(form.has_error('main_organizer', 'required'))

    def test_existing_tournament_can_be_edited_without_main_organizer(self):
        tournament = Tournament(pk=1)
        form_class = self.tournament_admin.get_form(self.request, tournament, change=True)
        form = form_class(data={}, instance=tournament)

        self.assertFalse(form.has_error('main_organizer'))


class OrganizerTournamentMembershipAdminTests(TestCase):
    def create_admin(self):
        return User.objects.create_superuser(
            username='organizer-membership-admin',
            email='organizer-membership-admin@example.com',
            password='AdminPass123!',
        )

    def create_tournament(self):
        return Tournament.objects.create(
            name='Admin Organizer Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            format='swiko',
        )

    def test_organizer_is_an_autocomplete_field_on_the_inline(self):
        self.assertIn('organizer', OrganizerTournamentMembershipInline.autocomplete_fields)

    def test_organizer_inline_is_registered_before_arbiter_and_team_inlines(self):
        self.assertEqual(ArbiterTeamTournamentAdminInline.inlines[0], OrganizerTournamentMembershipInline)

    def test_tournament_change_page_renders_organizer_autocomplete_for_existing_row(self):
        tournament = self.create_tournament()
        organizer = Player.objects.create(
            user=User.objects.create_user(username='admin-inline-co-organizer'),
            name='Admin-Inline',
            surname='Organizer',
            birth_date=date(1990, 1, 1),
            gender='M',
        )
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=organizer)
        self.client.force_login(self.create_admin())

        response = self.client.get('/admin/federation/tournament/{}/change/'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="id_organizertournamentmembership_set-0-organizer"')


class PlayerTournamentListTests(TestCase):
    def create_player(self, username='player-page', insurance_expiration_date=None):
        user = User.objects.create_user(username=username)
        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
            insurance_expiration_date=insurance_expiration_date,
        )

    def test_player_tournament_table_shows_place_range_and_tournament_power(self):
        player = self.create_player('range-player')
        team = Team.objects.create(name='Range Team')
        PlayerTeamMembership.objects.create(team=team, player=player, is_capitan=True)
        tournament = Tournament.objects.create(
            name='Playoff Cup',
            category='open',
            is_goes_to_rating=True,
            place='Київ',
            start_date=timezone.localdate() - timedelta(days=7),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            format='swiko',
            power='12.3456',
            is_processing_finished=True,
        )
        TeamTournamentMembership.objects.create(
            tournament=tournament,
            team=team,
            place_min=5,
            place_max=8,
            power='3.2100',
            rating_points='14.5000',
        )

        response = self.client.get(f'/player/{player.pk}')
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertIn('pt-col-strength', content)
        self.assertNotIn('pt-col-tournament-power', content)
        self.assertNotIn('pt-col-power', content)
        self.assertIn('tournament-power-badge', content)
        self.assertIn('tournament-power-4', content)
        self.assertIn('team-power-badge', content)
        self.assertNotIn('tournament-power-label', content)
        self.assertContains(response, 'sort=place&amp;direction=asc#player-history')
        self.assertContains(response, '/vite/assets/player-profile-')
        self.assertNotContains(response, 'style-v2.css')
        self.assertIn('>5-8</span>', content)
        self.assertIn('<span class="pt-tournament-location">Київ</span>', content)
        self.assertIn('<span class="ptm-location">Київ</span>', content)
        self.assertNotIn('>c. Київ<', content)
        self.assertNotIn('>с. Київ<', content)

        table_body = content.split('<tbody>', 1)[1]
        self.assertLess(
            table_body.index('class="pt-col-strength"'),
            table_body.index('class="pt-col-points"'),
        )

    def test_player_history_sorts_before_paginating_and_preserves_the_sort_in_page_links(self):
        player = self.create_player('paged-history')
        team = Team.objects.create(name='History Team')
        PlayerTeamMembership.objects.create(team=team, player=player, is_capitan=True)
        for points in range(26):
            tournament = Tournament.objects.create(
                name=f'History Cup {points}',
                category='open',
                start_date=timezone.localdate() - timedelta(days=points + 1),
                is_processing_finished=True,
            )
            TeamTournamentMembership.objects.create(tournament=tournament, team=team, rating_points=points)

        path = f'/player/{player.pk}'
        query = {'sort': 'points', 'direction': 'desc', 'per_page': 25}
        response = self.client.get(path, query)
        self.assertContains(response, f'{path}?sort=points&amp;direction=desc&amp;per_page=25&amp;page=2#player-history')
        points = [row['team_rating_points'] for row in response.context['player_tournament_rows']]
        self.assertEqual(points, list(range(25, 0, -1)))

        response = self.client.get(path, dict(query, page=2))
        self.assertEqual([row['team_rating_points'] for row in response.context['player_tournament_rows']], [0])

    def test_player_tournament_table_shows_placeholder_team_power_badge(self):
        player = self.create_player('missing-team-power-player')
        team = Team.objects.create(name='Missing Power Team')
        PlayerTeamMembership.objects.create(team=team, player=player, is_capitan=True)
        tournament = Tournament.objects.create(
            name='Missing Team Power Cup',
            category='open',
            is_goes_to_rating=True,
            start_date=timezone.localdate() - timedelta(days=7),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            format='swiko',
            power='11.3700',
            is_processing_finished=True,
        )
        TeamTournamentMembership.objects.create(
            tournament=tournament,
            team=team,
            place_min=9,
            place_max=16,
            power='0.0000',
        )

        response = self.client.get(f'/player/{player.pk}')
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'player-team-power-missing')
        self.assertContains(response, '<span>---</span>', html=True)
        self.assertIn('team-power-badge player-team-power-missing', content)
        table_strength_cell = re.search(
            r'<td class="pt-col-strength"[^>]*>(.*?)</td>',
            content,
            re.S,
        ).group(1)
        self.assertLess(
            table_strength_cell.index('player-team-power-missing'),
            table_strength_cell.index('tournament-power-badge tournament-power-'),
        )

    def test_player_page_shows_single_national_team_chip_for_multiple_memberships(self):
        player = self.create_player('national-team-player')
        men_veterans = National_team.objects.create(name='Veterans Men')
        women_veterans = National_team.objects.create(name='Veterans Women')
        PlayerNational_teamMembership.objects.create(
            player=player,
            team=men_veterans,
            position='player',
        )
        PlayerNational_teamMembership.objects.create(
            player=player,
            team=women_veterans,
            position='player',
        )

        response = self.client.get(f'/player/{player.pk}')
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(content.count('player-chip-national-team'), 1)

    def test_player_profile_does_not_show_insurance_details(self):
        valid_until = timezone.localdate() + timedelta(days=30)
        player = self.create_player(
            'insured-player',
            insurance_expiration_date=valid_until,
        )

        with override('uk'):
            response = self.client.get(f'/player/{player.pk}')
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('Страхування', content)
        self.assertNotIn('дійсне до', content)
        self.assertNotIn(valid_until.strftime('%d.%m.%Y'), content)


class TournamentRegistrationLifecycleTests(TestCase):
    def setUp(self):
        self.now = timezone.make_aware(datetime.datetime(2026, 6, 15, 9, 0))

    def create_tournament(self, deadline):
        return Tournament.objects.create(
            name='Registration Lifecycle Cup',
            category='open',
            place='Київ',
            start_date=self.now.date(),
            start_time=datetime.time(12, 0),
            end_date=self.now.date(),
            date_registration_stop=deadline,
            number_of_players_in_team_min=1,
            number_of_players_in_team_max=1,
            format='ko',
        )

    def create_player(self):
        user = User.objects.create_user(username='registration-player')
        return Player.objects.create(
            user=user,
            name='Registration',
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def test_extending_closed_deadline_reopens_same_day_registration(self):
        tournament = self.create_tournament(self.now - timedelta(minutes=1))

        with patch('django.utils.timezone.now', return_value=self.now):
            self.assertFalse(tournament.is_registration_opened())
            self.assertNotEqual(_tournament_status_key(tournament), 'registration_open')

            tournament.date_registration_stop = self.now + timedelta(hours=1)
            tournament.save(update_fields=['date_registration_stop'])

            self.assertTrue(tournament.is_registration_opened())
            self.assertEqual(_tournament_status_key(tournament), 'registration_open')

    def test_registration_post_is_blocked_when_closed_and_allowed_after_reopening(self):
        tournament = self.create_tournament(self.now - timedelta(minutes=1))
        player = self.create_player()
        registration_url = f'/register/team/{tournament.pk}/'
        registration_data = {'players[1]': str(player.pk)}

        with patch('django.utils.timezone.now', return_value=self.now):
            closed_response = self.client.post(registration_url, registration_data)

            self.assertEqual(closed_response.status_code, 200)
            self.assertFalse(closed_response.context['is_registration_opened'])
            self.assertFalse(
                TeamTournamentMembership.objects.filter(tournament=tournament).exists()
            )

            tournament.date_registration_stop = self.now + timedelta(hours=1)
            tournament.save(update_fields=['date_registration_stop'])

            reopened_response = self.client.post(registration_url, registration_data)

            self.assertEqual(reopened_response.status_code, 302)
            self.assertTrue(
                TeamTournamentMembership.objects.filter(tournament=tournament).exists()
            )


class TournamentPowerAdminActionTests(SimpleTestCase):
    def run_action(self, tournament):
        request = SimpleNamespace(POST={'post': 'yes'})
        with (
            patch('federation.admin_actions.tournament.messages.success') as success,
            patch('federation.admin_actions.tournament.messages.error') as error,
            patch('federation.admin_actions.tournament.transaction.atomic', return_value=nullcontext()),
        ):
            recalculate_power(None, request, [tournament])
        return success, error

    def test_recalculates_provisional_power_before_processing_is_ready(self):
        tournament = SimpleNamespace(
            name='Registration Cup',
            recalculate_power_for_current_state=Mock(return_value=True),
        )

        success, error = self.run_action(tournament)

        tournament.recalculate_power_for_current_state.assert_called_once_with()
        success.assert_called_once()
        error.assert_not_called()

    def test_provisional_power_recalculation_reports_success(self):
        memberships = [
            SimpleNamespace(power=Decimal('31.0000'), recalculate_power=Mock()),
            SimpleNamespace(power=Decimal('8.3125'), recalculate_power=Mock()),
        ]
        tournament = Tournament(
            name='Registration Cup',
            category='open',
            number_of_players_in_team_min=2,
        )
        tournament.get_teams_count = Mock(return_value=len(memberships))
        tournament.get_teams = Mock(side_effect=[memberships, memberships])
        tournament.save = Mock()

        result = tournament.recalculate_power_on_registration()

        self.assertTrue(result)
        self.assertEqual(tournament.power, Decimal('2.45703125'))
        tournament.save.assert_called_once_with()

    def test_power_recalculation_uses_provisional_calculation_before_processing_is_ready(self):
        tournament = Tournament(is_ready_for_processing=False)
        tournament.recalculate_power = Mock()
        tournament.recalculate_power_on_registration = Mock(return_value=True)

        result = tournament.recalculate_power_for_current_state()

        self.assertTrue(result)
        tournament.recalculate_power_on_registration.assert_called_once_with()
        tournament.recalculate_power.assert_not_called()

    def test_power_recalculation_uses_final_calculation_after_processing_is_ready(self):
        tournament = Tournament(is_ready_for_processing=True)
        tournament.recalculate_power = Mock()
        tournament.recalculate_power_on_registration = Mock()

        result = tournament.recalculate_power_for_current_state()

        self.assertTrue(result)
        tournament.recalculate_power.assert_called_once_with()
        tournament.recalculate_power_on_registration.assert_not_called()

    def test_admin_inline_team_change_refreshes_power_for_current_state(self):
        tournament = SimpleNamespace(
            is_processing_closed=Mock(return_value=False),
            recalculate_power_for_current_state=Mock(return_value=True),
        )
        form = SimpleNamespace(instance=tournament)
        formset = SimpleNamespace(
            model=TeamTournamentMembership,
            forms=[SimpleNamespace(has_changed=Mock(return_value=True))],
        )
        tournament_admin = ArbiterTeamTournamentAdminInline(Tournament, AdminSite())

        with patch('django.contrib.admin.options.ModelAdmin.save_formset'):
            tournament_admin.save_formset(None, form, formset, True)

        tournament.recalculate_power_for_current_state.assert_called_once_with()


@override_settings(MEDIA_URL='/media/')
class TournamentTeamExportJsonTests(TestCase):
    def create_club(self, name, short_name, logo):
        return Club.objects.create(
            name=name,
            short_name=short_name,
            address='Kyiv',
            logo=logo,
        )

    def create_player(
        self,
        username,
        club=None,
        rating='0.0000',
        avatar='',
        is_licence_active=True,
        licence_number=None,
        insurance_expiration_date=None,
    ):
        user = User.objects.create_user(username=username)
        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
            current_club=club,
            current_rating=Decimal(rating),
            is_licence_active=is_licence_active,
            licence_number=licence_number if licence_number is not None else username,
            avatar=avatar,
            insurance_expiration_date=insurance_expiration_date,
        )

    def create_tournament(self, requires_insurance=False):
        return Tournament.objects.create(
            name='Export Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            format='swiko',
            requires_insurance=requires_insurance,
        )

    def create_team_membership(self, tournament, players, name, place_min, power='0.0000', coach=None):
        team = Team.objects.create(name=name)
        for index, player in enumerate(players):
            PlayerTeamMembership.objects.create(team=team, player=player, is_capitan=index == 0)

        return TeamTournamentMembership.objects.create(
            tournament=tournament,
            team=team,
            place_min=place_min,
            power=Decimal(power),
            coach=coach,
        )

    def test_json_export_includes_images_shared_club_power_and_player_rating_places(self):
        club = self.create_club('Kyiv Petanque Club', 'KPC', 'clubs/kpc.png')
        other_club = self.create_club('Lviv Petanque Club', 'LPC', 'clubs/lpc.png')
        self.create_player('ranking-leader', club=other_club, rating='200.0000')
        first = self.create_player('first', club=club, rating='100.0000', avatar='avatars/first.png')
        second = self.create_player('second', club=club, rating='50.0000', avatar='avatars/second.png')
        mixed = self.create_player('mixed', club=other_club, rating='25.0000')
        tournament = self.create_tournament()
        same_club_membership = self.create_team_membership(
            tournament,
            [first, second],
            'Kyiv Pair',
            place_min=1,
            power='12.3400',
        )
        self.create_team_membership(
            tournament,
            [first, mixed],
            'Mixed Pair',
            place_min=2,
            power='8.0000',
        )

        response = self.client.get('/tournament/team_export/{}'.format(tournament.pk), {'format': 'json'})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['tournament']['player_rating_field'], 'current_rating')
        same_club_team = data['teams'][0]
        self.assertEqual(same_club_team['id'], same_club_membership.team.pk)
        self.assertEqual(same_club_team['team_power'], '12.3400')
        self.assertEqual(same_club_team['power'], '12.3400')
        self.assertEqual(same_club_team['club'], {
            'id': club.pk,
            'name': 'Kyiv Petanque Club',
            'short_name': 'KPC',
            'logo_url': 'http://testserver/media/clubs/kpc.png',
        })
        self.assertEqual(same_club_team['club_logo_url'], 'http://testserver/media/clubs/kpc.png')

        players_by_id = {player['id']: player for player in same_club_team['players']}
        self.assertEqual(players_by_id[first.pk]['avatar_url'], 'http://testserver/media/avatars/first.png')
        self.assertEqual(players_by_id[first.pk]['club_short_name'], 'KPC')
        self.assertEqual(players_by_id[first.pk]['club_logo_url'], 'http://testserver/media/clubs/kpc.png')
        self.assertEqual(players_by_id[first.pk]['rating'], '100.0000')
        self.assertEqual(players_by_id[first.pk]['rating_field'], 'current_rating')
        self.assertEqual(players_by_id[first.pk]['rating_place'], 2)
        self.assertEqual(players_by_id[second.pk]['avatar_url'], 'http://testserver/media/avatars/second.png')
        self.assertEqual(players_by_id[second.pk]['rating_place'], 3)

        mixed_team = data['teams'][1]
        self.assertIsNone(mixed_team['club'])
        self.assertIsNone(mixed_team['club_logo_url'])

    def test_json_export_marks_player_insurance_validity(self):
        insured = self.create_player(
            'export-insured',
            insurance_expiration_date=timezone.localdate() + timedelta(days=1),
        )
        expired = self.create_player(
            'export-expired',
            insurance_expiration_date=timezone.localdate() - timedelta(days=1),
        )
        uninsured = self.create_player('export-uninsured')

        tournament = self.create_tournament(requires_insurance=True)
        self.create_team_membership(tournament, [insured, expired], 'Insured Pair', place_min=1)
        self.create_team_membership(tournament, [uninsured, insured], 'Uninsured Pair', place_min=2)

        response = self.client.get('/tournament/team_export/{}'.format(tournament.pk), {'format': 'json'})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data['tournament']['requires_insurance'])
        players_by_id = {
            player['id']: player
            for team in data['teams']
            for player in team['players']
        }
        self.assertTrue(players_by_id[insured.pk]['insurance_valid'])
        self.assertFalse(players_by_id[expired.pk]['insurance_valid'])
        self.assertFalse(players_by_id[uninsured.pk]['insurance_valid'])

    def test_json_export_marks_insurance_valid_when_not_required(self):
        expired = self.create_player(
            'optional-export-expired',
            insurance_expiration_date=timezone.localdate() - timedelta(days=1),
        )
        uninsured = self.create_player('optional-export-uninsured')

        tournament = self.create_tournament()
        self.create_team_membership(tournament, [expired, uninsured], 'Optional Pair', place_min=1)

        response = self.client.get('/tournament/team_export/{}'.format(tournament.pk), {'format': 'json'})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data['tournament']['requires_insurance'])
        players = data['teams'][0]['players']
        self.assertTrue(all(player['insurance_valid'] for player in players))

    def test_json_export_includes_coach_when_assigned(self):
        coach = self.create_player('export-coach')
        first = self.create_player('coach-team-first')
        second = self.create_player('coach-team-second')
        tournament = self.create_tournament()
        self.create_team_membership(tournament, [first, second], 'Coached Pair', place_min=1, coach=coach)

        response = self.client.get('/tournament/team_export/{}'.format(tournament.pk), {'format': 'json'})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['teams'][0]['coach']['id'], coach.pk)
        self.assertEqual(data['teams'][0]['coach']['name'], coach.name)
        self.assertEqual(data['teams'][0]['coach']['surname'], coach.surname)

    def test_json_export_coach_is_null_when_not_assigned(self):
        first = self.create_player('nocoach-team-first')
        second = self.create_player('nocoach-team-second')
        tournament = self.create_tournament()
        self.create_team_membership(tournament, [first, second], 'Uncoached Pair', place_min=1)

        response = self.client.get('/tournament/team_export/{}'.format(tournament.pk), {'format': 'json'})

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsNone(data['teams'][0]['coach'])


class TournamentPageCoachDisplayTests(TestCase):
    def create_player(self, username):
        return Player.objects.create(
            user=User.objects.create_user(username=username),
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def create_tournament(self):
        return Tournament.objects.create(
            name='Coach Display Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            format='swiko',
        )

    def create_team(self, name, players):
        team = Team.objects.create(name=name)
        for index, player in enumerate(players):
            PlayerTeamMembership.objects.create(team=team, player=player, is_capitan=index == 0)
        return team

    def test_tournament_page_shows_coach_name_and_link(self):
        coach = self.create_player('display-coach')
        first = self.create_player('display-player-one')
        second = self.create_player('display-player-two')
        tournament = self.create_tournament()
        team = self.create_team('Coached Pair', [first, second])
        tournament.add_team(team, coach_id=coach.pk)

        response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-team-coach-cell')
        self.assertContains(response, coach.get_name())
        self.assertContains(response, '/player/{}'.format(coach.pk))

    def test_team_actions_column_collapses_without_permission(self):
        tournament = self.create_tournament()
        first = self.create_player('registered-player-one')
        second = self.create_player('registered-player-two')
        team = self.create_team('Registered Pair', [first, second])
        tournament.add_team(team)
        url = f'/tournament/{tournament.pk}'

        response = self.client.get(url)
        self.assertContains(response, 'no-team-actions')
        self.assertNotContains(response, 'tournament-team-delete-form')

        administrator = User.objects.create(username='team-administrator', is_superuser=True)
        self.client.force_login(administrator)
        response = self.client.get(url)
        self.assertNotContains(response, 'no-team-actions')
        self.assertContains(response, 'tournament-team-delete-form')

    def test_tournament_page_shows_dash_when_no_coach_assigned(self):
        first = self.create_player('nocoach-player-one')
        second = self.create_player('nocoach-player-two')
        tournament = self.create_tournament()
        team = self.create_team('Uncoached Pair', [first, second])
        tournament.add_team(team)

        response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-team-coach-cell')

    def test_tournament_page_shows_coach_column_for_single_player_format_with_rating_points(self):
        coach = self.create_player('single-format-coach')
        participant = self.create_player('single-format-participant')
        tournament = Tournament.objects.create(
            name='Coach Display Singles Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            number_of_players_in_team_min=1,
            number_of_players_in_team_max=1,
            format='swiko',
            is_goes_to_rating=True,
        )
        team = self.create_team('Solo Participant', [participant])
        tournament.add_team(team, coach_id=coach.pk)

        response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-team-coach-cell')
        self.assertContains(response, coach.get_name())

    def test_tournament_page_puts_coach_column_after_athletes_column(self):
        coach = self.create_player('column-order-coach')
        first = self.create_player('column-order-player-one')
        second = self.create_player('column-order-player-two')
        tournament = self.create_tournament()
        team = self.create_team('Column Order Pair', [first, second])
        tournament.add_team(team, coach_id=coach.pk)

        response = self.client.get('/tournament/{}'.format(tournament.pk))
        html = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertLess(
            html.index('<th scope="col" class="tournament-team-athletes-col">'),
            html.index('<th scope="col" class="tournament-team-coach-col">'),
        )
        self.assertLess(
            html.index('<td class="tournament-team-athletes-cell"'),
            html.index('<td class="tournament-team-coach-cell"'),
        )

    def test_tournament_page_mobile_card_shows_coach_below_roster_as_meta_line(self):
        coach = self.create_player('meta-line-coach')
        first = self.create_player('meta-line-player-one')
        second = self.create_player('meta-line-player-two')
        tournament = self.create_tournament()
        team = self.create_team('Meta Line Pair', [first, second])
        tournament.add_team(team, coach_id=coach.pk)

        response = self.client.get('/tournament/{}'.format(tournament.pk))
        html = response.content.decode()

        meta_line = re.search(
            r'<p class="tournament-team-mobile-meta">(.*?)</p>',
            html,
            re.S,
        ).group(1)

        self.assertEqual(response.status_code, 200)
        self.assertIn('tournament-team-mobile-meta-label', meta_line)
        self.assertIn('class="tournament-team-captain-name"', meta_line)
        self.assertIn(coach.get_name(), meta_line)
        self.assertIn('/player/{}'.format(coach.pk), meta_line)
        self.assertLess(
            html.index('tournament-team-mobile-roster'),
            html.index('tournament-team-mobile-meta'),
        )

    def test_tournament_page_mobile_card_omits_coach_meta_line_when_no_coach(self):
        first = self.create_player('no-meta-line-player-one')
        second = self.create_player('no-meta-line-player-two')
        tournament = self.create_tournament()
        team = self.create_team('No Meta Line Pair', [first, second])
        tournament.add_team(team)

        response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-team-mobile-roster')
        self.assertNotContains(response, 'tournament-team-mobile-meta')


class TournamentDelegationsOrganizerDisplayTests(TestCase):
    def create_player(self, username):
        return Player.objects.create(
            user=User.objects.create_user(username=username),
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def create_tournament(self):
        return Tournament.objects.create(
            name='Delegations Organizer Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            format='swiko',
        )

    def test_tournament_page_shows_co_organizer_card_without_main_organizer(self):
        tournament = self.create_tournament()
        co_organizer = self.create_player('delegations-co-organizer')
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=co_organizer)

        response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-person-card-organizer')
        self.assertContains(response, co_organizer.get_name())
        self.assertContains(response, '/player/{}'.format(co_organizer.pk))
        self.assertNotContains(response, 'tournament-detail-empty-card')

    def test_tournament_page_shows_both_main_organizer_and_co_organizer(self):
        tournament = self.create_tournament()
        main_organizer = self.create_player('delegations-main-organizer')
        co_organizer = self.create_player('delegations-second-co-organizer')
        tournament.main_organizer = main_organizer
        tournament.save(update_fields=['main_organizer'])
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=co_organizer)

        response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, main_organizer.get_name())
        self.assertContains(response, co_organizer.get_name())
        self.assertContains(response, 'tournament-person-card-organizer', count=2)

    def test_tournament_page_empty_state_unaffected_without_any_organizers_or_arbiters(self):
        tournament = self.create_tournament()

        response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-detail-empty-card')

    def test_organizer_role_label_uses_get_role_display(self):
        tournament = self.create_tournament()
        co_organizer = self.create_player('delegations-role-label-organizer')
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=co_organizer)

        with override('uk'):
            response = self.client.get('/tournament/{}'.format(tournament.pk))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Організатор')


    def test_main_people_stay_visible_and_other_people_are_collapsed(self):
        tournament = self.create_tournament()
        organizer = self.create_player('main-organizer')
        head = self.create_player('head-arbiter')
        head.arbiter_level = 'national'
        head.save(update_fields=['arbiter_level'])
        other = self.create_player('other-arbiter')
        other.arbiter_level = 'club'
        other.save(update_fields=['arbiter_level'])
        co_organizer = self.create_player('co-organizer')
        tournament.main_organizer = organizer
        tournament.save(update_fields=['main_organizer'])
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=organizer)
        OrganizerTournamentMembership.objects.create(tournament=tournament, organizer=co_organizer)
        ArbiterTournamentMembership.objects.create(tournament=tournament, arbiter=head)
        ArbiterTournamentMembership.objects.create(tournament=tournament, arbiter=head, is_main_arbiter=True)
        ArbiterTournamentMembership.objects.create(tournament=tournament, arbiter=other)
        ArbiterTournamentMembership.objects.create(tournament=tournament, arbiter=other)
        ArbiterTournamentMembership.objects.create(tournament=tournament, arbiter=None)

        with override('uk'):
            response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['additional_people_count'], 2)
        self.assertEqual([m.arbiter_id for m in response.context['head_arbiters']], [head.pk])
        self.assertEqual([m.arbiter_id for m in response.context['other_arbiters']], [other.pk])
        visible, collapsed = response.content.decode().split('<details class="tournament-people-more">')
        self.assertIn(organizer.get_name(), visible)
        self.assertIn(head.get_name(), visible)
        self.assertNotIn(other.get_name(), visible)
        self.assertNotIn(co_organizer.get_name(), visible)
        self.assertIn(other.get_name(), collapsed)
        self.assertIn(co_organizer.get_name(), collapsed)
        self.assertContains(response, 'Головний арбітр (НК)')
        self.assertContains(response, 'Арбітр (II)')
        self.assertContains(response, 'class="tournament-person-card tournament-person-card-arbiter"', count=2)

    def test_arbiter_short_categories_use_official_abbreviations(self):
        from federation.templatetags.app_filters import arbiter_category_short

        with override('uk'):
            for level, expected in (('club', 'II'), ('regional', 'I'), ('national', 'НК'),
                                    ('euro', 'CEP'), ('fipjp', 'FIPJP'), ('arbiter', ''), ('', '')):
                with self.subTest(level=level):
                    self.assertEqual(arbiter_category_short(SimpleNamespace(arbiter_level=level)), expected)


class TournamentTeamExportCsvTests(TestCase):
    def create_club(self, name, short_name):
        return Club.objects.create(
            name=name,
            short_name=short_name,
            address='Kyiv',
        )

    def create_player(self, username, club=None, gender='M'):
        user = User.objects.create_user(username=username)
        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender=gender,
            current_club=club,
        )

    def create_tournament(self, players_per_team=2):
        return Tournament.objects.create(
            name='Export Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            number_of_players_in_team_min=players_per_team,
            number_of_players_in_team_max=players_per_team,
            format='swiko',
        )

    def create_team_membership(self, tournament, players, name, place_min):
        team = Team.objects.create(name=name)
        for index, player in enumerate(players):
            PlayerTeamMembership.objects.create(team=team, player=player, is_capitan=index == 0)

        return TeamTournamentMembership.objects.create(
            tournament=tournament,
            team=team,
            place_min=place_min,
        )

    def get_csv_rows(self, response):
        content = response.content.decode('utf-8')
        return list(csv.reader(content.splitlines(), delimiter=';'))

    def test_csv_export_header_rows(self):
        club = self.create_club('Kyiv Petanque Club', 'KPC')
        first = self.create_player('first', club=club)
        second = self.create_player('second', club=club)
        tournament = self.create_tournament(players_per_team=2)
        self.create_team_membership(tournament, [first, second], 'Kyiv Pair', place_min=1)

        response = self.client.get('/tournament/team_export/{}'.format(tournament.pk), {'format': 'csv'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv;charset=utf-8')
        rows = self.get_csv_rows(response)
        self.assertEqual(rows[0], [str(tournament.number_of_players_in_team_min)])
        self.assertEqual(rows[1], [
            'LASTNAME1', 'FIRSTNAME1', 'GENDER1', 'CLUB1',
            'LASTNAME2', 'FIRSTNAME2', 'GENDER2', 'CLUB2',
            'NAME', 'SEED', 'STATUS', 'RANK',
        ])

    def test_csv_export_emits_one_row_per_team_with_player_fields(self):
        club = self.create_club('Kyiv Petanque Club', 'KPC')
        other_club = self.create_club('Lviv Petanque Club', 'LPC')
        first = self.create_player('first', club=club, gender='M')
        second = self.create_player('second', club=other_club, gender='F')
        third = self.create_player('third', club=club, gender='M')
        fourth = self.create_player('fourth', club=None, gender='F')
        tournament = self.create_tournament(players_per_team=2)
        self.create_team_membership(tournament, [first, second], 'Kyiv Pair', place_min=1)
        self.create_team_membership(tournament, [third, fourth], 'Mixed Pair', place_min=2)

        response = self.client.get('/tournament/team_export/{}'.format(tournament.pk), {'format': 'csv'})

        rows = self.get_csv_rows(response)
        data_rows = rows[2:]
        self.assertEqual(len(data_rows), 2)

        rows_by_team_name = {row[8]: row for row in data_rows}
        self.assertEqual(set(rows_by_team_name.keys()), {'Kyiv Pair', 'Mixed Pair'})

        kyiv_row = rows_by_team_name['Kyiv Pair']
        self.assertEqual(
            {tuple(kyiv_row[0:4]), tuple(kyiv_row[4:8])},
            {
                (first.name, first.surname, first.gender, club.name),
                (second.name, second.surname, second.gender, other_club.name),
            },
        )
        self.assertEqual(kyiv_row[9], '0')
        self.assertEqual(kyiv_row[10], '')
        self.assertEqual(kyiv_row[11], '')

        mixed_row = rows_by_team_name['Mixed Pair']
        self.assertEqual(
            {tuple(mixed_row[0:4]), tuple(mixed_row[4:8])},
            {
                (third.name, third.surname, third.gender, club.name),
                (fourth.name, fourth.surname, fourth.gender, ''),
            },
        )


class OptionalRegistrationEmailTests(TestCase):
    @override_settings(DEBUG=True, RECAPTCHA_PUBLIC_KEY=None, RECAPTCHA_PRIVATE_KEY=None)
    def test_ukrainian_player_registration_allows_blank_email(self):
        form = RegistrationPlayerForm(data={
            'name': 'Blank',
            'surname': 'Email',
            'birth_date': '1990-01-01',
            'country': 'UA',
            'email': '',
            'password': 'StrongPass123!',
            'password_confirm': 'StrongPass123!',
            'gender': 'M',
        })

        form.is_valid()

        self.assertNotIn('email', form.errors)

    def test_ukrainian_player_without_email_does_not_need_confirmation_prompt(self):
        user = User.objects.create_user(username='no-email-player')
        Player.objects.create(
            user=user,
            name='No',
            surname='Email',
            birth_date=date(1990, 1, 1),
            country='UA',
            gender='M',
        )

        self.assertFalse(_needs_email_prompt(user))

    def test_pending_email_confirmation_still_needs_prompt(self):
        user = User.objects.create_user(username='pending-email-player', email='pending@example.com')
        Player.objects.create(
            user=user,
            name='Pending',
            surname='Email',
            birth_date=date(1990, 1, 1),
            country='UA',
            gender='M',
        )
        EmailConfirmation.objects.create(user=user, email=user.email)

        self.assertTrue(_needs_email_prompt(user))


class PublicAccountFormTests(TestCase):
    def test_login_preserves_identifier_and_next_after_a_failed_submission(self):
        User.objects.create_user(username='forms-login', email='login@example.com', password='Passphrase-2026')
        response = self.client.post('/login/', {
            'username': 'login@example.com', 'password': 'incorrect', 'next': '/documents/',
        })

        self.assertTrue(response.context['form'].non_field_errors())
        self.assertContains(response, 'value="login@example.com"')
        self.assertContains(response, 'name="next" value="/documents/"')
        self.assertNotContains(response, 'incorrect')
        self.assertNotContains(response, 'style-v2.css')
        self.assertNotContains(response, 'jquery')

        response = self.client.post('/login/', {
            'username': 'login@example.com', 'password': 'Passphrase-2026', 'next': '/documents/',
        })
        self.assertRedirects(response, '/documents/', fetch_redirect_response=False)

    def test_confirmation_prompt_keeps_field_error_and_confirmation_link_works(self):
        user = User.objects.create_user(username='forms-confirm')
        User.objects.create_user(username='existing-email', email='taken@example.com')
        prompt = '/email/prompt/'
        self.assertRedirects(self.client.get(prompt), '/login/?next=/email/prompt/', fetch_redirect_response=False)
        self.client.force_login(user)

        invalid = self.client.post(prompt, {'email': 'taken@example.com'})
        self.assertContains(invalid, 'value="taken@example.com"')
        self.assertContains(invalid, 'aria-describedby="id_email_error"')

        sent = self.client.post(prompt, {'email': 'new@example.com', 'next': '/documents/'})
        self.assertRedirects(sent, '/email/prompt/?sent=1&next=%2Fdocuments%2F')
        confirmation = EmailConfirmation.objects.get(user=user)
        confirmation_url = f'/email/confirm/{confirmation.token}/'
        self.assertIn(confirmation_url, mail.outbox[0].body)
        self.assertContains(self.client.get(confirmation_url), 'new@example.com')
        user.refresh_from_db()
        self.assertEqual(user.email, 'new@example.com')
        self.assertContains(self.client.get(confirmation_url), '/email/prompt/')

    def test_password_reset_rejects_unknown_email_and_follows_email_link(self):
        user = User.objects.create_user(username='forms-reset', email='reset@example.com', password='Passphrase-2026')
        route = '/password-reset/'
        invalid = self.client.post(route, {'email': 'missing@example.com'})
        self.assertContains(invalid, 'value="missing@example.com"')
        self.assertContains(invalid, 'aria-describedby="id_email_error"')

        self.assertRedirects(self.client.post(route, {'email': user.email}), '/password-reset/done/')
        link = re.search(r'href="([^"]+/password-reset/[^"]+)"', mail.outbox[0].body).group(1)
        reset = self.client.get(urlsplit(link).path)
        self.assertTrue(reset.url.endswith('/set-password/'))
        invalid = self.client.post(reset.url, {'new_password1': 'NewPassphrase-2026', 'new_password2': 'mismatch'})
        self.assertContains(invalid, 'aria-describedby="id_new_password2_helptext id_new_password2_error"')
        self.assertNotContains(invalid, 'value="NewPassphrase-2026"')

        self.assertRedirects(self.client.post(reset.url, {
            'new_password1': 'NewPassphrase-2026', 'new_password2': 'NewPassphrase-2026',
        }), '/password-reset/complete/')
        user.refresh_from_db()
        self.assertTrue(user.check_password('NewPassphrase-2026'))


@override_settings(DEBUG=True, RECAPTCHA_PUBLIC_KEY=None, RECAPTCHA_PRIVATE_KEY=None)
class PlayerRegistrationRedesignTests(TestCase):
    def registration_data(self, **overrides):
        data = {
            'name': 'No',
            'surname': 'Password',
            'patronymic': 'Required',
            'birth_date': '01.01.1990',
            'country': 'UA',
            'gender': 'M',
            'licence_number': '',
            'autocaptcha_token': '',
        }
        data.update(overrides)
        return data

    def test_page_uses_redesigned_form_custom_date_picker_and_search_panel(self):
        response = self.client.get('/register/player/')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'public-form-panel')
        self.assertContains(response, 'player-registration.js')
        self.assertContains(response, 'player-lookup.js')
        self.assertNotContains(response, 'style-v2.css')
        self.assertNotContains(response, 'jquery')
        self.assertContains(response, 'id="player-existence-search"')
        self.assertContains(response, 'data-search-url="/api/players_list/list/"')
        self.assertContains(response, 'data-date-picker')
        self.assertContains(response, 'data-date-picker-panel')
        self.assertContains(response, 'id="id_birth_date"')
        self.assertContains(response, 'inputmode="numeric"')
        self.assertContains(response, 'id="account-access-field-group"')
        self.assertContains(response, 'id="id_email"')
        self.assertContains(response, 'id="id_password"')
        self.assertContains(response, 'id="id_password_confirm"')
        self.assertNotContains(response, 'type="date"')
        self.assertNotContains(response, '$(".dateinput").datepicker')

    def test_invalid_birth_date_is_preserved_with_its_accessible_error(self):
        response = self.client.post('/register/player/', self.registration_data(birth_date='31.02.1990'))

        self.assertContains(response, 'value="31.02.1990"')
        self.assertContains(response, 'href="#id_birth_date"')
        self.assertContains(response, 'aria-describedby="id_birth_date_helptext id_birth_date_error"')
        self.assertContains(response, 'aria-invalid="true"')

    def test_registration_form_accepts_redesigned_required_fields_without_password(self):
        form = RegistrationPlayerForm(data=self.registration_data())

        self.assertTrue(form.is_valid(), form.errors.as_json())

    def test_registration_form_rejects_future_birth_date(self):
        future_birth_date = timezone.localdate() + timedelta(days=1)
        form = RegistrationPlayerForm(data=self.registration_data(
            birth_date=future_birth_date.strftime('%d.%m.%Y'),
        ))

        self.assertFalse(form.is_valid())
        self.assertIn('birth_date', form.errors)

    def test_player_registration_creates_user_with_unusable_password(self):
        response = self.client.post('/register/player/', self.registration_data())

        self.assertEqual(response.status_code, 302)
        player = Player.objects.get(name='No', surname='Password')
        self.assertFalse(player.user.has_usable_password())

    def test_player_registration_does_not_log_in_new_user(self):
        admin = User.objects.create_superuser(username='registering-admin', password='Pass1234!')
        self.client.force_login(admin)

        response = self.client.post('/register/player/', self.registration_data(name='Added', surname='ByAdmin'))

        player = Player.objects.get(name='Added', surname='ByAdmin')
        self.assertRedirects(response, '/player/{}'.format(player.pk), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session['_auth_user_id']), admin.pk)

    def test_non_ukrainian_registration_ignores_optional_account_fields(self):
        form = RegistrationPlayerForm(data=self.registration_data(
            country='PL',
            patronymic='Should clear',
            email='ignored@example.com',
            password='StrongPass123!',
            password_confirm='StrongPass123!',
        ))

        self.assertTrue(form.is_valid(), form.errors.as_json())
        self.assertEqual(form.cleaned_data['patronymic'], '')
        self.assertEqual(form.cleaned_data['email'], '')
        self.assertEqual(form.cleaned_data['password'], '')

    @patch('federation.views.register.send_confirmation_email')
    def test_player_registration_with_account_credentials_sets_email_password_and_confirmation(self, send_email):
        response = self.client.post('/register/player/', self.registration_data(
            name='Cabinet',
            surname='Access',
            email='cabinet-access@example.com',
            password='StrongPass123!',
            password_confirm='StrongPass123!',
        ))

        self.assertEqual(response.status_code, 302)
        player = Player.objects.get(name='Cabinet', surname='Access')
        self.assertEqual(player.user.email, 'cabinet-access@example.com')
        self.assertTrue(player.user.has_usable_password())
        self.assertTrue(player.user.check_password('StrongPass123!'))
        confirmation = EmailConfirmation.objects.get(user=player.user)
        self.assertEqual(confirmation.email, 'cabinet-access@example.com')
        send_email.assert_called_once()


@override_settings(DEBUG=True, RECAPTCHA_PUBLIC_KEY=None, RECAPTCHA_PRIVATE_KEY=None)
class TeamRegistrationRedesignTests(TestCase):
    def test_page_uses_tournament_detail_summary_and_hides_export_actions(self):
        start_date = (timezone.now() + timedelta(days=30)).date()
        tournament = Tournament.objects.create(
            name='International Cup',
            category='away',
            place='Польща',
            start_date=start_date,
            start_time=datetime.time(10, 0),
            date_registration_stop=timezone.now() + timedelta(days=29),
            number_of_players_in_team_min=1,
            number_of_players_in_team_max=1,
            teams_limit=100,
            format='swiko',
        )

        response = self.client.get(f'/register/team/{tournament.pk}')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-detail-breadcrumbs')
        self.assertContains(response, 'tournament-detail-title')
        self.assertContains(response, 'registration-team-form')
        self.assertContains(response, '/vite/assets/tournament-summary-')
        self.assertContains(response, '/vite/assets/public-forms-')
        self.assertNotContains(response, '/vite/assets/tournament-detail-')
        self.assertNotContains(response, 'jquery')
        self.assertNotContains(response, 'select2.min')
        self.assertContains(response, 'data-roster-picker')
        self.assertContains(response, 'player-lookup.js')
        self.assertContains(response, 'id="player-existence-search" type="search"')
        self.assertContains(response, 'tournament-registration-add-player-link')
        self.assertContains(response, '1 гравець')
        self.assertContains(response, 'Польща')
        self.assertContains(response, 'name="players[1]"')
        self.assertNotContains(response, 'tournament-detail-export')
        self.assertNotContains(response, 'style-v2.css')
        self.assertNotContains(response, 'portal-ui.js')

        tournament.date_registration_stop = timezone.now() - timedelta(minutes=1)
        tournament.save(update_fields=['date_registration_stop'])
        closed = self.client.get(f'/register/team/{tournament.pk}')
        self.assertNotContains(closed, 'registration-team-form')
        self.assertContains(closed, '/vite/assets/tournament-summary-')
        self.assertNotContains(closed, '/vite/assets/tournament-detail-')
        self.assertNotContains(closed, 'jquery')
        self.assertNotContains(closed, 'select2.min')
        self.assertNotContains(closed, 'data-roster-picker')
        self.assertNotContains(closed, 'player-lookup.js')
        self.assertNotContains(closed, 'id="player-existence-search"')

    def test_team_registration_fields_render_capitan_first(self):
        start_date = (timezone.now() + timedelta(days=30)).date()
        tournament = Tournament.objects.create(
            name='International Cup',
            category='away',
            place='Польща',
            start_date=start_date,
            start_time=datetime.time(10, 0),
            date_registration_stop=timezone.now() + timedelta(days=29),
            number_of_players_in_team_min=3,
            number_of_players_in_team_max=4,
            teams_limit=100,
            format='swiko',
        )

        response = self.client.get(f'/register/team/{tournament.pk}')

        content = response.content.decode()
        player_field_positions = [
            content.index('name="players[1]"'),
            content.index('name="players[2]"'),
            content.index('name="players[3]"'),
            content.index('name="players[4]"'),
        ]
        self.assertEqual(player_field_positions, sorted(player_field_positions))

    def test_team_registration_form_keeps_capitan_first_team_creation_order(self):
        start_date = (timezone.now() + timedelta(days=30)).date()
        tournament = Tournament.objects.create(
            name='International Cup',
            category='away',
            place='Польща',
            start_date=start_date,
            start_time=datetime.time(10, 0),
            date_registration_stop=timezone.now() + timedelta(days=29),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            teams_limit=100,
            format='swiko',
        )
        capitan = Player.objects.create(
            user=User.objects.create_user(username='team-capitan'),
            name='Team',
            surname='Capitan',
            birth_date=date(1990, 1, 1),
            gender='M',
        )
        teammate = Player.objects.create(
            user=User.objects.create_user(username='team-player'),
            name='Team',
            surname='Player',
            birth_date=date(1991, 1, 1),
            gender='M',
        )

        form = RegistrationTeamForm(
            data={
                'players[1]': str(capitan.pk),
                'players[2]': str(teammate.pk),
            },
            tournament=tournament,
        )

        self.assertTrue(form.is_valid(), form.errors.as_json())
        self.assertEqual(form.verified_player_ids, [teammate.pk, capitan.pk])

        team = Team.get_or_create_for_players(list(reversed(form.verified_player_ids)))

        self.assertEqual(team.get_capitan(), capitan)

    def test_team_registration_form_rejects_non_numeric_player_id(self):
        start_date = (timezone.now() + timedelta(days=30)).date()
        tournament = Tournament.objects.create(
            name='International Cup',
            category='away',
            place='Польща',
            start_date=start_date,
            start_time=datetime.time(10, 0),
            date_registration_stop=timezone.now() + timedelta(days=29),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            teams_limit=100,
            format='swiko',
        )
        teammate = Player.objects.create(
            user=User.objects.create_user(username='team-player-nonnumeric'),
            name='Team',
            surname='Player',
            birth_date=date(1991, 1, 1),
            gender='M',
        )

        form = RegistrationTeamForm(
            data={
                'players[1]': 'abc',
                'players[2]': str(teammate.pk),
            },
            tournament=tournament,
        )

        self.assertFalse(form.is_valid())


class TeamRegistrationFormCoachTests(TestCase):
    def create_tournament(self):
        return Tournament.objects.create(
            name='Coach Form Cup',
            category='open',
            place='Kyiv',
            start_date=date(2026, 6, 1),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            format='swiko',
        )

    def create_player(self, username):
        return Player.objects.create(
            user=User.objects.create_user(username=username),
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def test_coach_field_is_optional(self):
        tournament = self.create_tournament()
        first = self.create_player('coach-form-first')
        second = self.create_player('coach-form-second')

        form = RegistrationTeamForm(
            data={'players[1]': str(first.pk), 'players[2]': str(second.pk)},
            tournament=tournament,
        )

        self.assertTrue(form.is_valid(), form.errors.as_json())
        self.assertIsNone(form.verified_coach_id)

    def test_coach_field_resolves_to_verified_coach_id(self):
        tournament = self.create_tournament()
        first = self.create_player('coach-form-third')
        second = self.create_player('coach-form-fourth')
        coach = self.create_player('coach-form-coach')

        form = RegistrationTeamForm(
            data={'players[1]': str(first.pk), 'players[2]': str(second.pk), 'coach': str(coach.pk)},
            tournament=tournament,
        )

        self.assertTrue(form.is_valid(), form.errors.as_json())
        self.assertEqual(form.verified_coach_id, coach.pk)

    def test_coach_can_overlap_with_roster_or_other_teams(self):
        tournament = self.create_tournament()
        first = self.create_player('coach-form-fifth')
        second = self.create_player('coach-form-sixth')
        # `first` is both a roster player and the selected coach: no overlap check applies.
        form = RegistrationTeamForm(
            data={'players[1]': str(first.pk), 'players[2]': str(second.pk), 'coach': str(first.pk)},
            tournament=tournament,
        )

        self.assertTrue(form.is_valid(), form.errors.as_json())
        self.assertEqual(form.verified_coach_id, first.pk)

    def test_coach_field_rejects_nonexistent_player_id(self):
        tournament = self.create_tournament()
        first = self.create_player('coach-form-seventh')
        second = self.create_player('coach-form-eighth')

        form = RegistrationTeamForm(
            data={'players[1]': str(first.pk), 'players[2]': str(second.pk), 'coach': '999999'},
            tournament=tournament,
        )

        self.assertFalse(form.is_valid())

    def test_coach_field_rejects_non_numeric_id(self):
        tournament = self.create_tournament()
        first = self.create_player('coach-form-ninth')
        second = self.create_player('coach-form-tenth')

        form = RegistrationTeamForm(
            data={'players[1]': str(first.pk), 'players[2]': str(second.pk), 'coach': 'abc'},
            tournament=tournament,
        )

        self.assertFalse(form.is_valid())


class TeamRegistrationCoachPersistenceTests(TestCase):
    def create_tournament(self):
        return Tournament.objects.create(
            name='Coach Persistence Cup',
            category='open',
            place='Kyiv',
            start_date=(timezone.now() + timedelta(days=30)).date(),
            date_registration_stop=timezone.now() + timedelta(days=29),
            number_of_players_in_team_min=2,
            number_of_players_in_team_max=2,
            teams_limit=100,
            format='swiko',
        )

    def create_player(self, username):
        return Player.objects.create(
            user=User.objects.create_user(username=username),
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
        )

    def test_register_team_persists_selected_coach(self):
        tournament = self.create_tournament()
        first = self.create_player('coach-persist-first')
        second = self.create_player('coach-persist-second')
        coach = self.create_player('coach-persist-coach')

        response = self.client.post(f'/register/team/{tournament.pk}/', {
            'players[1]': str(first.pk),
            'players[2]': str(second.pk),
            'coach': str(coach.pk),
        })

        self.assertEqual(response.status_code, 302)
        membership = TeamTournamentMembership.objects.get(tournament=tournament)
        self.assertEqual(membership.coach, coach)

    def test_register_team_without_coach_leaves_it_blank(self):
        tournament = self.create_tournament()
        first = self.create_player('coach-persist-third')
        second = self.create_player('coach-persist-fourth')

        response = self.client.post(f'/register/team/{tournament.pk}/', {
            'players[1]': str(first.pk),
            'players[2]': str(second.pk),
        })

        self.assertEqual(response.status_code, 302)
        membership = TeamTournamentMembership.objects.get(tournament=tournament)
        self.assertIsNone(membership.coach)

    def test_team_registration_page_renders_coach_field(self):
        tournament = self.create_tournament()

        response = self.client.get(f'/register/team/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="coach"')
        self.assertContains(response, 'id="id_coach_search" type="text" role="combobox"')
        self.assertContains(response, "placeholder=\"Ім'я або прізвище\"")


@override_settings(
    DEBUG=False,
    RECAPTCHA_PUBLIC_KEY='public-key',
    RECAPTCHA_PRIVATE_KEY='private-key',
    AUTO_CAPTCHA_SCORE_THRESHOLD=0.5,
)
class AutoCaptchaRegistrationTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def registration_data(self, **overrides):
        data = {
            'name': 'Auto',
            'surname': 'Human',
            'birth_date': '1990-01-01',
            'country': 'UA',
            'email': '',
            'password': 'StrongPass123!',
            'password_confirm': 'StrongPass123!',
            'gender': 'M',
            'autocaptcha_token': 'valid-token',
        }
        data.update(overrides)
        return data

    def request(self):
        return self.factory.post('/register/player/', REMOTE_ADDR='203.0.113.10')

    def mock_response(self, urlopen_mock, **overrides):
        payload = {
            'success': True,
            'score': 0.9,
            'action': 'player_registration',
        }
        payload.update(overrides)
        response = urlopen_mock.return_value.__enter__.return_value
        response.read.return_value = json.dumps(payload).encode('utf-8')

    def assert_non_field_error_code(self, form, code):
        errors = form.non_field_errors().as_data()
        self.assertTrue(errors)
        self.assertEqual(errors[0].code, code)

    @patch('federation.utils.autocaptcha.urlopen')
    def test_accepts_valid_automatic_verification(self, urlopen_mock):
        self.mock_response(urlopen_mock)
        form = RegistrationPlayerForm(data=self.registration_data(), request=self.request())

        self.assertTrue(form.is_valid(), form.errors.as_json())

        verify_request = urlopen_mock.call_args.args[0]
        verify_payload = parse_qs(verify_request.data.decode('utf-8'))
        self.assertEqual(verify_payload['secret'], ['private-key'])
        self.assertEqual(verify_payload['response'], ['valid-token'])
        self.assertEqual(verify_payload['remoteip'], ['203.0.113.10'])

    @patch('federation.utils.autocaptcha.urlopen')
    def test_rejects_missing_automatic_verification_token(self, urlopen_mock):
        form = RegistrationPlayerForm(
            data=self.registration_data(autocaptcha_token=''),
            request=self.request(),
        )

        self.assertFalse(form.is_valid())
        self.assert_non_field_error_code(form, 'autocaptcha_missing')
        urlopen_mock.assert_not_called()

    @patch('federation.utils.autocaptcha.urlopen')
    def test_rejects_low_automatic_verification_score(self, urlopen_mock):
        self.mock_response(urlopen_mock, score=0.1)
        form = RegistrationPlayerForm(data=self.registration_data(), request=self.request())

        self.assertFalse(form.is_valid())
        self.assert_non_field_error_code(form, 'autocaptcha_low_score')

    @patch('federation.utils.autocaptcha.urlopen')
    def test_rejects_wrong_automatic_verification_action(self, urlopen_mock):
        self.mock_response(urlopen_mock, action='login')
        form = RegistrationPlayerForm(data=self.registration_data(), request=self.request())

        self.assertFalse(form.is_valid())
        self.assert_non_field_error_code(form, 'autocaptcha_action')

    @override_settings(DEBUG=True, RECAPTCHA_PUBLIC_KEY=None, RECAPTCHA_PRIVATE_KEY=None)
    def test_debug_without_keys_allows_local_form_validation(self):
        form = RegistrationPlayerForm(
            data=self.registration_data(autocaptcha_token=''),
            request=self.request(),
        )

        self.assertTrue(form.is_valid(), form.errors.as_json())


class InitialLanguageMiddlewareTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def get_response(self, request):
        middleware = InitialLanguageMiddleware(LocaleMiddleware(lambda req: HttpResponse(get_language())))
        return middleware(request)

    def test_sets_ukrainian_for_ukraine_country_header(self):
        request = self.factory.get('/', HTTP_CF_IPCOUNTRY='UA')

        response = self.get_response(request)

        self.assertEqual(response.content.decode(), 'uk')
        self.assertEqual(response.cookies['django_language'].value, 'uk')

    def test_sets_english_for_non_ukraine_country_header(self):
        request = self.factory.get('/', HTTP_CF_IPCOUNTRY='PL')

        response = self.get_response(request)

        self.assertEqual(response.content.decode(), 'en')
        self.assertEqual(response.cookies['django_language'].value, 'en')

    def test_existing_language_cookie_takes_priority(self):
        request = self.factory.get('/', HTTP_CF_IPCOUNTRY='PL')
        request.COOKIES['django_language'] = 'uk'

        response = self.get_response(request)

        self.assertEqual(response.content.decode(), 'uk')
        self.assertNotIn('django_language', response.cookies)

    def test_missing_country_header_uses_default_language(self):
        request = self.factory.get('/', HTTP_ACCEPT_LANGUAGE='en')

        response = self.get_response(request)

        self.assertEqual(response.content.decode(), 'uk')
        self.assertEqual(response.cookies['django_language'].value, 'uk')


class StaticStorageTests(TestCase):
    def test_manifest_storage_does_not_crash_on_missing_entries(self):
        self.assertFalse(StaticStorage.manifest_strict)

    def test_shared_head_loads_built_bootstrap_theme_and_matching_script(self):
        response = self.client.get('/')

        self.assertContains(response, '/vite/assets/bootstrap-theme-')
        self.assertContains(response, 'bootstrap@5.3.9/dist/js/bootstrap.bundle.min.js')
        self.assertNotContains(response, '/static/bootstrap-theme.css')


@override_settings(CURRENT_COUNTRY='UA')
class TournamentListingPageTests(TestCase):
    def test_migrated_lists_load_shared_styles_without_the_legacy_stylesheet(self):
        for route in ('/tournaments/', '/players/licence', '/seasons/2024'):
            with self.subTest(route=route):
                response = self.client.get(route)

                self.assertContains(response, '/vite/assets/shell-')
                self.assertContains(response, '/vite/assets/list-ui-')
                self.assertNotContains(response, '/style-v2.css')
                self.assertNotContains(response, 'facebook-jssdk')

        home = self.client.get('/')
        self.assertContains(home, '/vite/assets/athlete-card-')
        self.assertContains(home, '/vite/assets/home-')
        self.assertContains(home, '/static/home-carousel.js?')
        self.assertNotContains(home, '/style-v2.css')
        self.assertNotContains(home, 'cdn.datatables.net')
        self.assertNotContains(home, 'fullcalendar@')
        self.assertNotContains(home, 'facebook-jssdk')

    def test_home_competitions_use_an_archive_panel_for_empty_lists(self):
        empty = self.client.get('/')
        self.assertContains(empty, 'landing-competition-empty', count=1)
        self.assertNotContains(empty, 'data-landing-carousel')
        self.assertContains(empty, 'href="/tournaments/?period=past"')

        self.create_tournament('Upcoming rated cup', is_rating=True, registration_days=5)
        mixed = self.client.get('/')
        self.assertContains(mixed, 'Upcoming rated cup')
        self.assertContains(mixed, 'btn portal-btn tournament-register-button')
        self.assertContains(mixed, 'data-bs-toggle="tooltip" data-bs-placement="top"')
        self.assertContains(mixed, 'data-landing-carousel', count=1)
        self.assertContains(mixed, 'landing-competition-empty', count=1)
        self.assertContains(mixed, 'href="/tournaments/past/non_rating"')

        self.create_tournament('Upcoming club cup')
        populated = self.client.get('/')
        self.assertContains(populated, 'Upcoming club cup')
        self.assertContains(populated, 'data-landing-carousel', count=2)
        self.assertNotContains(populated, 'landing-competition-empty')

    def test_home_shows_ongoing_and_upcoming_competitions_through_their_last_day(self):
        visible = []
        hidden = []
        for is_rating in (True, False):
            kind = 'rated' if is_rating else 'club'
            visible.append(self.create_tournament(f'Ongoing {kind}', start_offset=-2, end_offset=1, is_rating=is_rating))
            visible.append(self.create_tournament(f'Last day {kind}', start_offset=-2, end_offset=0, is_rating=is_rating))
            visible.append(self.create_tournament(f'Today {kind}', start_offset=0, is_rating=is_rating))
            visible.append(self.create_tournament(f'Upcoming {kind}', start_offset=1, is_rating=is_rating))
            hidden.append(self.create_tournament(f'Finished {kind}', start_offset=-2, end_offset=-1, is_rating=is_rating))
            hidden.append(self.create_tournament(f'Past one-day {kind}', start_offset=-1, is_rating=is_rating))

        response = self.client.get('/')

        for tournament in visible:
            self.assertContains(response, f'href="/tournament/{tournament.pk}"')
        for tournament in hidden:
            self.assertNotContains(response, f'href="/tournament/{tournament.pk}"')

    def test_public_pages_load_route_styles_without_jquery_or_datatables(self):
        tournament = self.create_tournament('Teams Cup')
        detail = self.client.get(f'/tournament/{tournament.pk}')
        self.assertContains(detail, '/vite/assets/tournament-summary-')
        self.assertContains(detail, '/vite/assets/tournament-detail-')
        self.assertNotContains(detail, '/style-v2.css')
        self.assertNotContains(detail, 'cdn.datatables.net/')
        self.assertNotContains(detail, 'jquery.min.js')

        clubs = self.client.get('/clubs/')
        self.assertContains(clubs, '/vite/assets/clubs-')
        self.assertNotContains(clubs, '/style-v2.css')

        for route in (
            '/', '/tournaments/', '/players/licence', '/seasons/2024', '/clubs/',
            '/documents/', '/calendar/', '/records/', '/statistics/', '/login/',
        ):
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertNotContains(response, 'cdn.datatables.net/')
                self.assertNotContains(response, 'jquery.min.js')

    def test_pages_without_tournament_badges_skip_the_stylesheet(self):
        for route in ('/records/', '/statistics/', '/clubs/'):
            with self.subTest(route=route):
                self.assertNotContains(self.client.get(route), '/vite/assets/tournament-badges-')

    def test_tournament_export_offers_csv_and_json_only(self):
        tournament = self.create_tournament('Teams Cup')
        export_url = f'/tournament/team_export/{tournament.pk}'
        detail = self.client.get(f'/tournament/{tournament.pk}')

        self.assertNotContains(detail, f'{export_url}?format=html')
        for export_format in ('csv', 'json'):
            self.assertContains(detail, f'{export_url}?format={export_format}')
        for query in ({}, {'format': 'html'}):
            self.assertEqual(self.client.get(export_url, query).status_code, 404)

    def test_statistics_renders_an_empty_year(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = 'en'
        response = self.client.get('/statistics/2000/')

        self.assertContains(response, 'No competitions found')
        self.assertNotContains(response, '/style-v2.css')

    def test_statistics_counts_competitions_by_organizing_club(self):
        club = Club.objects.create(name='Organizing Club', short_name='Organizers')
        self.create_tournament('First Cup', club=club)
        self.create_tournament('Second Cup', club=club)
        self.create_tournament('Cup without a club')

        response = self.client.get('/statistics/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['tournaments_data']['clubs'], [{'club': club, 'count': 2}])

    def test_team_power_sort_and_page_links_are_server_rendered(self):
        tournament = self.create_tournament('Team pagination cup', players_min=1)
        for index in range(26):
            player = self.create_player(f'team-sort-{index}')
            membership = self.register_player_for_tournament(tournament, player)
            membership.power = index
            membership.save(update_fields=['power'])

        url = f'/tournament/{tournament.pk}'
        response = self.client.get(url, {'sort': 'power', 'direction': 'asc', 'per_page': '25'})
        self.assertEqual([m.power for m in response.context['teams']], list(range(25)))
        self.assertContains(response, f'{url}?sort=power&amp;direction=asc&amp;per_page=25&amp;page=2#tournament-teams-title')
        self.assertNotContains(response, 'team-sort-25')

        next_page = self.client.get(url, {'sort': 'power', 'direction': 'asc', 'per_page': '25', 'page': '2'})
        self.assertEqual([m.power for m in next_page.context['teams']], [25])

    def create_tournament(
        self,
        name,
        start_offset=20,
        end_offset=None,
        is_rating=False,
        country='UA',
        category='open',
        registration_days=None,
        players_min=2,
        tournament_format='swiko',
        club=None,
        power='0',
        processed=False,
        meta=None,
        place='Київ',
        requires_insurance=False,
    ):
        start_date = timezone.localdate() + timedelta(days=start_offset)
        end_date = None
        if end_offset is not None:
            end_date = timezone.localdate() + timedelta(days=end_offset)

        date_registration_stop = None
        if registration_days is not None:
            date_registration_stop = timezone.now() + timedelta(days=registration_days)

        return Tournament.objects.create(
            name=name,
            category=category,
            is_goes_to_rating=is_rating,
            place=place,
            country=country,
            start_date=start_date,
            end_date=end_date,
            date_registration_stop=date_registration_stop,
            number_of_players_in_team_min=players_min,
            number_of_players_in_team_max=players_min,
            format=tournament_format,
            organizer_club=club,
            power=power,
            is_processing_finished=processed,
            meta=meta,
            requires_insurance=requires_insurance,
        )

    def create_player(self, username='history-player', insurance_expiration_date=None):
        user = User.objects.create_user(username=username)
        return Player.objects.create(
            user=user,
            name=username.title(),
            surname='Player',
            birth_date=date(1990, 1, 1),
            gender='M',
            insurance_expiration_date=insurance_expiration_date,
        )

    def register_player_for_tournament(self, tournament, player, place_min=0):
        team = Team.objects.create()
        PlayerTeamMembership.objects.create(team=team, player=player, is_capitan=True)
        return TeamTournamentMembership.objects.create(
            tournament=tournament,
            team=team,
            place_min=place_min,
        )

    def test_tournament_detail_shows_rating_column_without_points_until_processing_is_finished(self):
        tournament = self.create_tournament('Unprocessed rating cup', is_rating=True)
        player = self.create_player('unprocessed-player')
        membership = self.register_player_for_tournament(tournament, player, place_min=1)
        membership.rating_points = '14.5000'
        membership.save(update_fields=['rating_points'])

        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-team-score-col')
        self.assertContains(response, 'tournament-team-score-cell')
        self.assertContains(response, 'has-rating-points')
        self.assertNotContains(response, '14,50')

    def test_tournament_detail_shows_rating_points_after_processing_is_finished(self):
        tournament = self.create_tournament(
            'Processed rating cup',
            is_rating=True,
            processed=True,
        )
        player = self.create_player('processed-player')
        membership = self.register_player_for_tournament(tournament, player, place_min=1)
        membership.rating_points = '14.5000'
        membership.save(update_fields=['rating_points'])

        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-team-score-col')
        self.assertContains(response, 'tournament-team-score-cell')
        self.assertContains(response, 'has-rating-points')
        self.assertContains(response, '14,50')
        self.assertContains(response, 'tournament-team-mobile-card')
        self.assertContains(response, 'tournament-team-mobile-content')

    def test_tournament_detail_only_displays_public_admin_notes(self):
        delegate = self.create_player('delegate-player')
        tournament = self.create_tournament('Public Notes Cup')
        tournament.notes = 'Public tournament note'
        tournament.fee = 'Hidden fee note'
        tournament.meta = 'Hidden draw information'
        tournament.final_notes = 'Hidden final protocol note'
        tournament.federation_delegat = delegate
        tournament.save()

        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Public tournament note')
        html = response.content.decode()
        note_start = html.index('<div class="tournament-detail-note">')
        note_content_start = html.index('Public tournament note', note_start)
        self.assertNotIn('bi-info-circle', html[note_start:note_content_start])
        self.assertNotContains(response, 'Hidden fee note')
        self.assertNotContains(response, 'Hidden draw information')
        self.assertNotContains(response, 'Hidden final protocol note')
        self.assertNotContains(response, delegate.get_name())
        self.assertNotContains(response, 'tournament-notes-tab')
        self.assertNotContains(response, 'tournament_notes_content')

    def test_tournament_detail_ignores_technical_meta_for_status(self):
        tournament = self.create_tournament('Technical Meta Cup')
        tournament.meta = '111111111111111111'
        tournament.save(update_fields=['meta'])

        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '111111111111111111')

    def test_tournament_detail_manager_can_edit_public_notes_inline(self):
        admin = User.objects.create_superuser(
            username='tournament-admin',
            email='tournament-admin@example.com',
            password='password',
        )
        tournament = self.create_tournament('Editable Notes Cup')
        tournament.final_notes = 'Protocol-only note'
        tournament.save(update_fields=['final_notes'])

        self.client.force_login(admin)
        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-tournament-notes-edit')
        self.assertContains(response, 'tournament_detail_notes_content')
        self.assertContains(response, 'tournament-detail-empty-inline')

        response = self.client.post(
            f'/tournament/{tournament.pk}',
            {'tournament_detail_notes_content': 'Saved public note'},
        )

        self.assertEqual(response.status_code, 302)
        tournament.refresh_from_db()
        self.assertEqual(tournament.notes, 'Saved public note')
        self.assertEqual(tournament.final_notes, 'Protocol-only note')

    def test_tournament_detail_team_table_uses_plain_captain_and_lists_all_athletes(self):
        tournament = self.create_tournament('Captain Table Cup')
        captain = self.create_player('captain-table')
        teammate = self.create_player('teammate-table')
        team = Team.objects.create()
        PlayerTeamMembership.objects.create(team=team, player=captain, is_capitan=True)
        PlayerTeamMembership.objects.create(team=team, player=teammate)
        TeamTournamentMembership.objects.create(tournament=tournament, team=team)

        response = self.client.get(f'/tournament/{tournament.pk}')
        html = response.content.decode()
        captain_cell = re.search(
            r'<td class="tournament-team-name-cell"[^>]*>(.*?)</td>',
            html,
            re.S,
        ).group(1)
        athletes_cell = re.search(
            r'<td class="tournament-team-athletes-cell"[^>]*>(.*?)</td>',
            html,
            re.S,
        ).group(1)
        mobile_roster_section = re.search(
            r'<section class="tournament-team-mobile-people tournament-team-mobile-roster">'
            r'\s*<h3>.*?</h3>(.*?)</section>',
            html,
            re.S,
        ).group(1)

        self.assertEqual(response.status_code, 200)
        self.assertIn('class="tournament-team-captain-name"', captain_cell)
        self.assertIn(captain.get_name(), captain_cell)
        self.assertNotIn('tournament-team-player-avatar', captain_cell)
        self.assertNotIn('flag-icon', captain_cell)
        self.assertIn(captain.get_name(), mobile_roster_section)
        self.assertIn(teammate.get_name(), mobile_roster_section)
        self.assertIn('tournament-team-player is-captain', mobile_roster_section)
        self.assertEqual(mobile_roster_section.count('tournament-team-captain-badge'), 1)
        captain_badge = re.search(
            r'<span class="tournament-team-captain-badge".*?</span>',
            mobile_roster_section,
            re.S,
        ).group(0)
        self.assertIn('data-bs-toggle="tooltip"', captain_badge)
        self.assertIn('aria-label=', captain_badge)
        self.assertIn('bi bi-star-fill', captain_badge)
        self.assertIn(captain.get_name(), athletes_cell)
        self.assertIn(teammate.get_name(), athletes_cell)
        self.assertContains(response, '?sort=place&amp;direction=asc#tournament-teams-title')
        self.assertContains(response, '?sort=power&amp;direction=desc#tournament-teams-title')
        self.assertContains(response, 'tournament-team-mobile-sort-button is-active" aria-current="true"')
        self.assertContains(response, 'class="tournament-team-player-label"')
        self.assertContains(response, 'class="tournament-team-player-country"')

    def test_tournament_detail_marks_uninsured_players_for_admin_when_insurance_is_required(self):
        admin = User.objects.create_superuser(
            username='insurance-warning-admin',
            email='insurance-warning-admin@example.com',
            password='password',
        )
        tournament = self.create_tournament(
            'Insurance Required Cup',
            requires_insurance=True,
        )
        uninsured_player = self.create_player('uninsured-player')
        insured_player = self.create_player(
            'insured-tournament-player',
            insurance_expiration_date=timezone.localdate() + timedelta(days=1),
        )
        self.register_player_for_tournament(tournament, uninsured_player)
        self.register_player_for_tournament(tournament, insured_player)

        self.client.force_login(admin)
        with override('uk'):
            response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-detail-chip-insurance')
        self.assertContains(response, 'Необхідне страхування')
        self.assertContains(
            response,
            'tournament-team-insurance-marker tournament-team-insurance-warning d-inline-flex align-items-center flex-shrink-0 ms-1',
            count=2,
        )
        self.assertNotContains(response, 'tournament-team-insurance-valid')
        self.assertContains(response, 'bi-shield-exclamation', count=2)
        self.assertContains(response, 'bi-shield-check', count=1)
        self.assertContains(response, 'Страхування відсутнє або прострочене')
        self.assertNotContains(response, 'Страхування дійсне до {}'.format(insured_player.insurance_expiration_date.strftime('%d.%m.%Y')))

    def test_tournament_detail_marks_uninsured_players_for_main_organizer(self):
        organizer = self.create_player('insurance-organizer')
        tournament = self.create_tournament(
            'Organizer Insurance Required Cup',
            requires_insurance=True,
        )
        tournament.main_organizer = organizer
        tournament.save(update_fields=['main_organizer'])
        uninsured_player = self.create_player('organizer-uninsured-player')
        self.register_player_for_tournament(tournament, uninsured_player)

        self.client.force_login(organizer.user)
        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-team-insurance-warning', count=2)

    def test_tournament_detail_hides_uninsured_marker_when_tournament_is_finished(self):
        admin = User.objects.create_superuser(
            username='finished-insurance-warning-admin',
            email='finished-insurance-warning-admin@example.com',
            password='password',
        )
        tournament = self.create_tournament(
            'Finished Insurance Required Cup',
            start_offset=-2,
            requires_insurance=True,
        )
        uninsured_player = self.create_player('finished-uninsured-player')
        self.register_player_for_tournament(tournament, uninsured_player)

        self.client.force_login(admin)
        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'tournament-team-insurance-marker')

    def test_tournament_detail_hides_uninsured_marker_from_regular_users(self):
        regular_user = User.objects.create_user(username='regular-insurance-viewer')
        tournament = self.create_tournament(
            'Hidden Insurance Warning Cup',
            requires_insurance=True,
        )
        uninsured_player = self.create_player('hidden-uninsured-player')
        self.register_player_for_tournament(tournament, uninsured_player)

        self.client.force_login(regular_user)
        with override('uk'):
            response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'tournament-team-insurance-marker')
        self.assertNotContains(response, 'Страхування відсутнє або прострочене')

    def test_tournament_detail_hides_uninsured_marker_from_public_users(self):
        tournament = self.create_tournament(
            'Public Hidden Insurance Warning Cup',
            requires_insurance=True,
        )
        uninsured_player = self.create_player('public-hidden-uninsured-player')
        self.register_player_for_tournament(tournament, uninsured_player)

        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'tournament-team-insurance-marker')

    def test_tournament_detail_does_not_mark_players_when_insurance_is_optional(self):
        tournament = self.create_tournament('Insurance Optional Cup')
        player = self.create_player('optional-insurance-player')
        self.register_player_for_tournament(tournament, player)

        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'tournament-detail-chip-insurance')
        self.assertNotContains(response, 'tournament-team-insurance-marker')

    def test_tournaments_list_shows_insurance_icon_in_status_column(self):
        self.create_tournament('Insured List Cup', requires_insurance=True)

        with override('uk'):
            response = self.client.get('/tournaments/', {'period': 'future'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'tournament-status-insurance')
        self.assertContains(response, 'Необхідне страхування')

    def test_tournaments_list_hides_insurance_icon_when_not_required(self):
        self.create_tournament('Plain List Cup')

        response = self.client.get('/tournaments/', {'period': 'future'})

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'tournament-status-insurance')

    def test_tournament_detail_unready_tournament_does_not_show_place_editor(self):
        admin = User.objects.create_superuser(
            username='place-editor-admin',
            email='place-editor-admin@example.com',
            password='password',
        )
        tournament = self.create_tournament('Unready Places Cup', is_rating=True)
        player = self.create_player('unready-place-player')
        self.register_player_for_tournament(tournament, player)

        self.client.force_login(admin)
        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'pt-place-chip')
        self.assertContains(response, '<span class="pt-place-value">-</span>', html=True)
        self.assertNotContains(response, 'class="tournament-ranking-place-input tournament-place-field-min"')
        self.assertNotContains(response, 'class="tournament-ranking-place-input tournament-place-field-max"')

    def test_tournament_detail_single_player_table_shows_club(self):
        club = Club.objects.create(
            name='Kyiv Petanque Club',
            short_name='KPC',
            address='Kyiv',
            logo='clubs/kpc.png',
        )
        tournament = self.create_tournament('Tete Club Cup', players_min=1)
        player = self.create_player('club-participant')
        player.current_club = club
        player.save(update_fields=['current_club'])
        self.register_player_for_tournament(tournament, player, place_min=1)

        response = self.client.get(f'/tournament/{tournament.pk}')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'is-single-player-format')
        self.assertContains(response, 'tournament-team-club-col')
        self.assertContains(response, 'tournament-team-club-cell')
        self.assertContains(response, 'tournament-team-club-logo')
        self.assertContains(response, 'tournament-team-club-name')
        self.assertContains(response, 'tournament-team-player-club-mobile')
        self.assertNotContains(response, 'tournament-team-mobile-club-link')
        self.assertContains(response, 'KPC')

    def test_rating_route_preset_shows_future_rating_rows_and_strength(self):
        self.create_tournament('Rating Cup', is_rating=True, power='22.2800')
        self.create_tournament('Community Cup', is_rating=False, power='18.5000')

        response = self.client.get('/tournaments/future/rating')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Rating Cup')
        self.assertNotContains(response, 'Community Cup')
        self.assertContains(response, 'tournament-strength-column')
        self.assertContains(response, 'tournament-power-badge')
        self.assertEqual(response.context['filters']['period'], 'future')
        self.assertEqual(response.context['filters']['rating_type'], 'rating')

    def test_non_rating_route_preset_shows_strength_column(self):
        self.create_tournament('Rating Cup', is_rating=True, power='22.2800')
        self.create_tournament('Community Cup', is_rating=False, power='18.5000')

        response = self.client.get('/tournaments/future/non_rating')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Community Cup')
        self.assertNotContains(response, 'Rating Cup')
        self.assertContains(response, 'tournament-strength-column')
        self.assertContains(response, 'tournament-power-badge')
        self.assertEqual(response.context['filters']['rating_type'], 'non_rating')

    def test_secondary_filters_and_registration_action_render(self):
        club = Club.objects.create(name='Kyiv Petanque Club', short_name='KPC', address='Kyiv')
        tournament = self.create_tournament(
            'Kyiv Open (жінки)',
            is_rating=False,
            registration_days=5,
            club=club,
            players_min=3,
        )
        tournament.total_number_of_teams = 12
        tournament.save(update_fields=['total_number_of_teams'])
        self.create_tournament('Another Cup', is_rating=False)

        response = self.client.get('/tournaments/', {
            'period': 'future',
            'q': 'Kyiv',
            'category': 'women',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Kyiv Open')
        self.assertNotContains(response, 'Another Cup')
        self.assertContains(response, 'Жінки')
        self.assertContains(response, 'KPC')
        self.assertContains(response, 'pilot-country-flag flag-icon flag-icon-ua')
        self.assertContains(response, '12 команд')
        self.assertContains(response, 'Взяти участь')

    def test_away_route_preset_enables_foreign_filter(self):
        self.create_tournament('Domestic Cup', country='UA', category='open')
        self.create_tournament('French Open', country='FR', category='away')

        response = self.client.get('/tournaments/future/away')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'French Open')
        self.assertNotContains(response, 'Domestic Cup')
        self.assertTrue(response.context['filters']['foreign'])

    def test_away_country_display_uses_place_country_and_avoids_duplicates(self):
        self.create_tournament('Spain Cup', country='UA', category='away', place='Іспанія')
        self.create_tournament('Slovakia Cup', country='SK', category='away', place='Словаччнина')
        self.create_tournament('Slovakia Address Cup', country='SK', category='away', place='Slovakia, Galanta')
        self.create_tournament('Poland Address Cup', country='PL', category='away', place='Poland, Zywiec, Kopernika 2')
        self.create_tournament('Czech Address Cup', country='CZ', category='away', place='Czech Republic, Liblice')

        response = self.client.get('/tournaments/future/away')

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Іспанія')
        self.assertContains(response, 'flag-icon-es')
        self.assertNotContains(response, 'Іспанія, Україна')
        self.assertNotContains(response, 'pilot-country-flag flag-icon flag-icon-ua')
        self.assertContains(response, 'Словаччина')
        self.assertContains(response, 'flag-icon-sk')
        self.assertNotContains(response, 'Словаччнина, Словаччина')
        self.assertNotContains(response, 'Словаччина, Словаччина')
        self.assertContains(response, 'Slovakia, Galanta')
        self.assertNotContains(response, 'Slovakia, Galanta, Словаччина')
        self.assertContains(response, 'Poland, Zywiec, Kopernika 2')
        self.assertNotContains(response, 'Poland, Zywiec, Kopernika 2, Польща')
        self.assertContains(response, 'Czech Republic, Liblice')
        self.assertNotContains(response, 'Czech Republic, Liblice, Чехія')

    def test_date_sort_can_be_reversed(self):
        self.create_tournament('Soon Cup', start_offset=5)
        self.create_tournament('Later Cup', start_offset=40)

        response = self.client.get('/tournaments/', {
            'period': 'future',
            'sort': 'date_desc',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['rows'][0]['title'], 'Later Cup')
        self.assertEqual(response.context['sort_state']['date_direction'], 'desc')
        self.assertNotIn('sort=date_desc', response.context['sort_state']['date_url'])

    def test_ongoing_period_uses_dates_only(self):
        self.create_tournament('Today Cup', start_offset=0)
        self.create_tournament('Multi Day Cup', start_offset=-1, end_offset=1)
        self.create_tournament('Past Single Day Cup', start_offset=-1)
        self.create_tournament('Future Cup', start_offset=1)

        response = self.client.get('/tournaments/', {'period': 'ongoing'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Today Cup')
        self.assertContains(response, 'Multi Day Cup')
        self.assertNotContains(response, 'Past Single Day Cup')
        self.assertNotContains(response, 'Future Cup')

    def test_past_period_tab_uses_desc_sort_by_default(self):
        self.create_tournament('Old Past Cup', start_offset=-40)
        self.create_tournament('Recent Past Cup', start_offset=-5)

        response = self.client.get('/tournaments/', {'period': 'future'})

        self.assertEqual(response.status_code, 200)
        past_tab = next(tab for tab in response.context['period_tabs'] if tab['key'] == 'past')
        self.assertNotIn('sort=date_asc', past_tab['url'])
        self.assertNotIn('sort=date_desc', past_tab['url'])

        past_response = self.client.get(past_tab['url'])
        self.assertEqual(past_response.status_code, 200)
        self.assertEqual(past_response.context['sort_state']['date_direction'], 'desc')
        self.assertEqual(past_response.context['rows'][0]['title'], 'Recent Past Cup')

    def test_past_listing_hides_unprocessed_tournament_after_auto_cancel_cutoff(self):
        stale = self.create_tournament('Stale Unprocessed Cup', start_offset=-31, end_offset=-30)
        recent = self.create_tournament('Recent Unprocessed Cup', start_offset=-30, end_offset=-29)
        processed = self.create_tournament(
            'Processed Old Cup',
            start_offset=-31,
            end_offset=-30,
            processed=True,
        )

        response = self.client.get('/tournaments/', {'period': 'past'})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(stale.is_auto_cancelled())
        self.assertFalse(recent.is_auto_cancelled())
        self.assertFalse(processed.is_auto_cancelled())
        self.assertNotContains(response, 'Stale Unprocessed Cup')
        self.assertContains(response, 'Recent Unprocessed Cup')
        self.assertContains(response, 'Processed Old Cup')
        past_tab = next(tab for tab in response.context['period_tabs'] if tab['key'] == 'past')
        self.assertEqual(past_tab['count'], 2)

    def test_player_history_hides_auto_cancelled_unprocessed_tournaments(self):
        player = self.create_player()
        stale = self.create_tournament('Stale Player Cup', start_offset=-31, end_offset=-30)
        recent = self.create_tournament('Recent Player Cup', start_offset=-30, end_offset=-29)
        processed = self.create_tournament(
            'Processed Player Cup',
            start_offset=-31,
            end_offset=-30,
            processed=True,
        )
        self.register_player_for_tournament(stale, player)
        self.register_player_for_tournament(recent, player, place_min=4)
        self.register_player_for_tournament(processed, player, place_min=2)

        response = self.client.get('/player/{}'.format(player.pk))

        self.assertEqual(response.status_code, 200)
        tournament_ids = {row['tournament'].pk for row in response.context['player_tournament_rows']}
        self.assertNotIn(stale.pk, tournament_ids)
        self.assertIn(recent.pk, tournament_ids)
        self.assertIn(processed.pk, tournament_ids)
        self.assertNotContains(response, 'Stale Player Cup')
        self.assertContains(response, 'Recent Player Cup')
        self.assertContains(response, 'Processed Player Cup')

    def test_period_counts_respect_secondary_filters(self):
        self.create_tournament('Shooting Cup', tournament_format='tir')
        self.create_tournament('Doublets Cup', players_min=2)

        response = self.client.get('/tournaments/', {
            'period': 'future',
            'format': 'shooting',
        })

        self.assertEqual(response.status_code, 200)
        future_tab = response.context['period_tabs'][0]
        self.assertEqual(future_tab['key'], 'future')
        self.assertEqual(future_tab['count'], 1)
        self.assertEqual(response.context['page_obj'].paginator.count, 1)

    def test_filter_form_offers_explicit_search_submission(self):
        self.create_tournament('Future Cup')
        self.client.cookies['django_language'] = 'en'

        response = self.client.get('/tournaments/', {'period': 'future'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'portal-filter-submit" type="submit"')
        self.assertContains(response, '>Search</button>')
        self.assertContains(response, 'name="q"')

    def test_tournament_name_has_full_name_tooltip(self):
        self.create_tournament('Full Cup (триплети, тур, чоловіки)', players_min=3)

        response = self.client.get('/tournaments/', {'period': 'future'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Full Cup')
        self.assertContains(response, 'title="Full Cup (триплети, тур, чоловіки)"')
        self.assertContains(response, 'data-bs-toggle="tooltip"')

    def test_tete_a_tete_listing_uses_player_count_label(self):
        tete = self.create_tournament('Tete Cup', players_min=1)
        tete.total_number_of_teams = 8
        tete.save(update_fields=['total_number_of_teams'])
        doublets = self.create_tournament('Doublets Cup', players_min=2)
        doublets.total_number_of_teams = 4
        doublets.save(update_fields=['total_number_of_teams'])

        response = self.client.get('/tournaments/', {'period': 'future'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '8 гравців')
        self.assertContains(response, '4 команди')
        self.assertNotContains(response, '8 команд')

    def test_tete_a_tete_listing_uses_localized_player_count_label(self):
        tete = self.create_tournament('Tete Cup', players_min=1)
        tete.total_number_of_teams = 1
        tete.save(update_fields=['total_number_of_teams'])
        self.client.cookies['django_language'] = 'en'

        response = self.client.get('/tournaments/', {'period': 'future'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '1 player')
        self.assertNotContains(response, '1 team')

    def test_default_tournament_page_size_for_desktop_and_phones(self):
        for index in range(26):
            self.create_tournament(f'Future Cup {index}')

        for headers, expected_size in (
            ({}, 25),
            ({'HTTP_SEC_CH_UA_MOBILE': '?1'}, 10),
            ({'HTTP_USER_AGENT': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'}, 10),
            ({'HTTP_USER_AGENT': 'Mozilla/5.0 (Linux; Android 15; Tablet)'}, 25),
        ):
            with self.subTest(headers=headers):
                response = self.client.get('/tournaments/', **headers)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.context['rows']), expected_size)
                self.assertNotIn('per_page', response.context['active_filters'])

    def test_explicit_page_size_is_preserved_even_when_it_matches_a_device_default(self):
        response = self.client.get('/tournaments/', {'per_page': '25'}, HTTP_SEC_CH_UA_MOBILE='?1')

        self.assertEqual(response.context['page_size'], 25)
        self.assertEqual(response.context['active_filters']['per_page'], 25)
        self.assertEqual(response.context['reset_url'], '/tournaments/?per_page=25')

    def test_per_page_param_limits_tournament_listing_to_five_rows(self):
        for index in range(6):
            self.create_tournament('Future Cup {}'.format(index), start_offset=index + 1)

        response = self.client.get('/tournaments/', {
            'period': 'future',
            'per_page': '5',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['page_size'], 5)
        self.assertEqual(response.context['page_obj'].paginator.per_page, 5)
        self.assertEqual(len(response.context['rows']), 5)
        self.assertContains(response, 'class="tournaments-mobile-list"')
        self.assertContains(response, 'per_page=5')
        self.assertContains(response, 'name="per_page" value="5" aria-current="true"')
        self.assertNotContains(response, 'data-responsive-page-size')
        self.assertNotContains(response, 'data-responsive-template-mount')
        self.assertContains(response, 'type="submit"')

    def test_english_listing_localizes_labels_and_keeps_key_based_filters(self):
        self.create_tournament('Junior Triples Cup (юніори)', players_min=3)
        self.create_tournament('Senior Doublets Cup', players_min=2)
        self.client.cookies['django_language'] = 'en'

        response = self.client.get('/tournaments/', {
            'period': 'future',
            'category': 'juniors',
            'format': 'triplets',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Tournaments')
        self.assertContains(response, 'Future')
        self.assertContains(response, 'Juniors')
        self.assertContains(response, 'Triples')
        self.assertNotContains(response, 'No club')
        self.assertNotContains(response, 'pilot-organizer')
        self.assertContains(response, '0 teams')
        self.assertContains(response, 'Junior Triples Cup')
        self.assertNotContains(response, 'Senior Doublets Cup')
        self.assertNotContains(response, 'Змагання не знайдено')
        self.assertEqual(response.context['page_obj'].paginator.count, 1)

    def test_create_button_is_visible_for_superuser(self):
        self.create_tournament('Future Cup')
        User.objects.create_superuser(
            username='any-superuser',
            email='any-superuser@example.com',
            password='secret',
        )

        self.client.login(username='any-superuser', password='secret')
        response = self.client.get('/tournaments/')

        self.assertContains(response, 'Додати турнір')

    def test_create_button_is_visible_for_non_superuser_with_explicit_permission(self):
        self.create_tournament('Future Cup')
        user = User.objects.create_user(
            username='granted-organizer',
            email='granted-organizer@example.com',
            password='secret',
        )
        permission = Permission.objects.get(content_type__app_label='federation', codename='add_tournament')
        user.user_permissions.add(permission)

        self.client.login(username='granted-organizer', password='secret')
        response = self.client.get('/tournaments/')

        self.assertContains(response, 'Додати турнір')

    def test_create_button_is_hidden_for_plain_authenticated_user(self):
        self.create_tournament('Future Cup')
        User.objects.create_user(
            username='plain-user',
            email='plain-user@example.com',
            password='secret',
        )

        self.client.login(username='plain-user', password='secret')
        response = self.client.get('/tournaments/')

        self.assertNotContains(response, 'Додати турнір')

    def test_admin_add_view_allows_user_with_permission(self):
        User.objects.create_superuser(
            username='admin-add-superuser',
            email='admin-add-superuser@example.com',
            password='secret',
        )
        self.client.login(username='admin-add-superuser', password='secret')

        response = self.client.get('/admin/federation/tournament/add/')

        self.assertEqual(response.status_code, 200)

    def test_admin_add_view_forbidden_without_permission(self):
        User.objects.create_user(
            username='admin-add-plain-staff',
            email='admin-add-plain-staff@example.com',
            password='secret',
            is_staff=True,
        )
        self.client.login(username='admin-add-plain-staff', password='secret')

        response = self.client.get('/admin/federation/tournament/add/')

        self.assertEqual(response.status_code, 403)


class TournamentCreatePermissionMigrationTests(TestCase):
    def _run_migration(self):
        from django.apps import apps as global_apps
        from django.db import connection
        from django.db.migrations.loader import MigrationLoader

        loader = MigrationLoader(connection)
        migration = None
        for (app_label, name), candidate in loader.disk_migrations.items():
            if app_label == 'federation' and name.endswith('grant_tournament_creation_permission'):
                migration = candidate
                break
        self.assertIsNotNone(migration, 'migration grant_tournament_creation_permission not found on disk')

        forwards = migration.operations[0].code
        forwards(global_apps, None)

    def test_grants_permission_to_matching_allowlisted_users(self):
        allowlist = [
            (1, 'andreyvoloshko'),
            (65, 'andriikamenev'),
            (84, 'olenakolodiy'),
            (1084, 'vsevolodprahnіtskij'),
            (1839, 'admin'),
        ]
        for user_id, username in allowlist:
            User.objects.create_user(id=user_id, username=username)

        self._run_migration()

        for user_id, username in allowlist:
            user = User.objects.get(id=user_id)
            self.assertTrue(user.has_perm('federation.add_tournament'))

    def test_skips_user_whose_username_no_longer_matches(self):
        User.objects.create_user(id=65, username='someone-else-now')

        self._run_migration()

        user = User.objects.get(id=65)
        self.assertFalse(user.has_perm('federation.add_tournament'))

    def test_skips_missing_user_ids_without_error(self):
        self._run_migration()


def _make_uploaded_image(width, height, image_format='JPEG', file_name='test.jpg',
                          content_type='image/jpeg'):
    buffer = BytesIO()
    Image.new('RGB', (width, height), color='red').save(buffer, format=image_format)
    return SimpleUploadedFile(file_name, buffer.getvalue(), content_type=content_type)


class ImageValidatorsTests(SimpleTestCase):
    def test_validate_image_file_size_accepts_file_under_limit(self):
        small_file = SimpleUploadedFile('small.jpg', b'x' * 1024, content_type='image/jpeg')

        self.assertIsNone(validate_image_file_size(small_file))

    def test_validate_image_file_size_rejects_file_over_limit(self):
        oversized_file = SimpleUploadedFile(
            'big.jpg', b'x' * (settings.MAX_UPLOAD_SIZE + 1), content_type='image/jpeg'
        )

        with self.assertRaises(ValidationError):
            validate_image_file_size(oversized_file)

    def test_validate_image_dimensions_accepts_image_within_limit(self):
        image = _make_uploaded_image(100, 100)

        self.assertIsNone(validate_image_dimensions(image))

    def test_validate_image_dimensions_rejects_image_over_limit(self):
        image = _make_uploaded_image(settings.MAX_IMAGE_DIMENSION_PX + 1, 10)

        with self.assertRaises(ValidationError):
            validate_image_dimensions(image)

    def test_validate_image_format_accepts_allowed_formats(self):
        for image_format in ('JPEG', 'PNG', 'WEBP'):
            with self.subTest(image_format=image_format):
                image = _make_uploaded_image(10, 10, image_format=image_format)

                self.assertIsNone(validate_image_format(image))

    def test_validate_image_format_rejects_disallowed_format(self):
        image = _make_uploaded_image(10, 10, image_format='BMP')

        with self.assertRaises(ValidationError):
            validate_image_format(image)

    def test_validate_image_format_rejects_spoofed_extension(self):
        # A file named .jpg whose actual content is a BMP must still be rejected —
        # validate_image_format checks Pillow's detected format, not the filename.
        image = _make_uploaded_image(10, 10, image_format='BMP', file_name='fake.jpg',
                                      content_type='image/jpeg')

        with self.assertRaises(ValidationError):
            validate_image_format(image)


class ImageFieldValidationTests(TestCase):
    def test_player_form_rejects_oversized_avatar(self):
        user = User.objects.create_user(username='avatar_size_test')
        player = Player.objects.create(
            user=user, name='Test', surname='Player', birth_date=date(1990, 1, 1),
        )
        oversized_file = SimpleUploadedFile(
            'big.jpg', b'x' * (settings.MAX_UPLOAD_SIZE + 1), content_type='image/jpeg'
        )

        form = PlayerForm(
            data={'name': 'Test', 'surname': 'Player', 'email': 'a@example.com',
                  'birth_date': '01.01.1990', 'gender': 'M', 'country': 'UA'},
            files={'avatar': oversized_file},
            instance=player,
        )

        self.assertFalse(form.is_valid())
        self.assertIn('avatar', form.errors)

    def test_player_form_rejects_disallowed_format_avatar(self):
        user = User.objects.create_user(username='avatar_format_test')
        player = Player.objects.create(
            user=user, name='Test', surname='Player', birth_date=date(1990, 1, 1),
        )
        bmp_file = _make_uploaded_image(10, 10, image_format='BMP', file_name='avatar.bmp',
                                         content_type='image/bmp')

        form = PlayerForm(
            data={'name': 'Test', 'surname': 'Player', 'email': 'a@example.com',
                  'birth_date': '01.01.1990', 'gender': 'M', 'country': 'UA'},
            files={'avatar': bmp_file},
            instance=player,
        )

        self.assertFalse(form.is_valid())
        self.assertIn('avatar', form.errors)

    def test_player_form_accepts_valid_avatar(self):
        user = User.objects.create_user(username='avatar_valid_test')
        player = Player.objects.create(
            user=user, name='Test', surname='Player', birth_date=date(1990, 1, 1),
        )
        valid_file = _make_uploaded_image(100, 100, image_format='JPEG', file_name='avatar.jpg')

        form = PlayerForm(
            data={'name': 'Test', 'surname': 'Player', 'email': 'a@example.com',
                  'birth_date': '01.01.1990', 'gender': 'M', 'country': 'UA'},
            files={'avatar': valid_file},
            instance=player,
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_club_admin_form_rejects_oversized_logo(self):
        # Django admin builds its ModelForm the same way modelform_factory does —
        # this proves the validators are shared between the profile and admin paths
        # without needing a full AdminSite/RequestFactory round trip.
        ClubForm = django_forms.modelform_factory(Club, fields=['name', 'short_name', 'address', 'logo'])
        oversized_file = SimpleUploadedFile(
            'big.jpg', b'x' * (settings.MAX_UPLOAD_SIZE + 1), content_type='image/jpeg'
        )

        form = ClubForm(
            data={'name': 'Test Club', 'short_name': 'TC', 'address': 'Test address'},
            files={'logo': oversized_file},
        )

        self.assertFalse(form.is_valid())
        self.assertIn('logo', form.errors)

    def test_player_form_accepts_blank_avatar(self):
        # avatar is optional (blank=True, null=True) — validators must not run on an
        # empty upload, and existing players/clubs without an avatar/logo must keep saving.
        user = User.objects.create_user(username='avatar_blank_test')
        player = Player.objects.create(
            user=user, name='Test', surname='Player', birth_date=date(1990, 1, 1),
        )

        form = PlayerForm(
            data={'name': 'Test', 'surname': 'Player', 'email': 'a@example.com',
                  'birth_date': '01.01.1990', 'gender': 'M', 'country': 'UA'},
            files={},
            instance=player,
        )

        self.assertTrue(form.is_valid(), form.errors)

    @override_settings(MAX_UPLOAD_SIZE=100)
    def test_player_form_rejects_valid_image_exceeding_lowered_size_limit(self):
        user = User.objects.create_user(username='avatar_real_oversize_test')
        player = Player.objects.create(
            user=user, name='Test', surname='Player', birth_date=date(1990, 1, 1),
        )
        # A genuinely decodable JPEG whose encoded size exceeds the (lowered) 100-byte
        # limit — proves validate_image_file_size fires through the full field pipeline,
        # not just Django's own "not a decodable image" base check (the gap the two
        # garbage-byte fixtures above don't cover).
        valid_but_oversized = _make_uploaded_image(200, 200, image_format='JPEG', file_name='big.jpg')

        form = PlayerForm(
            data={'name': 'Test', 'surname': 'Player', 'email': 'a@example.com',
                  'birth_date': '01.01.1990', 'gender': 'M', 'country': 'UA'},
            files={'avatar': valid_but_oversized},
            instance=player,
        )

        self.assertFalse(form.is_valid())
        self.assertIn('avatar', form.errors)
