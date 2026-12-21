import re

from django.shortcuts import render, redirect
from django.shortcuts import get_object_or_404
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from federation.models.tournament import Tournament, TeamTournamentMembership
from federation.forms.registration_team_form import RegistrationTeamForm
from federation.forms.registration_player_form import RegistrationPlayerForm
from federation.models.team import Team
from federation.models.player import Player
from federation.models.email_confirmation import EmailConfirmation
from federation.utils.autocaptcha import DEFAULT_ACTION as AUTOCAPTCHA_ACTION, get_public_key as get_autocaptcha_public_key
from federation.utils.email import send_confirmation_email
from django.contrib.auth.models import User
from django.contrib import messages
from django.utils.translation import gettext_lazy as _
from transliterate import translit


def generate_username(name, surname):
    raw_username = '{}{}'.format(name, surname).replace(' ', '')
    try:
        base_username = translit(raw_username, 'ru', reversed=True)
    except Exception:
        base_username = raw_username

    base_username = re.sub(r'[^A-Za-z0-9_@.+-]', '', base_username) or 'player'
    base_username = base_username[:140]
    username = base_username
    counter = 1
    while User.objects.filter(username=username).exists():
        suffix = str(counter)
        username = '{}{}'.format(base_username[:150 - len(suffix)], suffix)
        counter += 1
    return username


@require_http_methods(['GET', 'POST'])
@transaction.atomic
def register_team(request, tournament_id, membership_id=None):
    from federation.views.tournaments import _build_tournament_detail

    tournaments = Tournament.objects.all()
    if request.method == 'POST':
        tournaments = tournaments.select_for_update()
    tournament = get_object_or_404(tournaments, pk=tournament_id)
    can_manage_teams = tournament.can_manage_team_registrations(request.user)
    is_registration_opened = not tournament.is_processing_closed() and (
        tournament.is_registration_opened() or can_manage_teams
    )

    membership = None
    existing_roster = []
    initial = {}
    form_action = reverse('register_team', args=[tournament.pk])
    if membership_id is not None:
        if not can_manage_teams:
            raise PermissionDenied
        membership = get_object_or_404(
            tournament.teamtournamentmembership_set.select_related('team'), pk=membership_id,
        )
        if membership.team_id is not None:
            existing_roster = list(
                membership.team.playerteammembership_set.filter(player__isnull=False)
                .order_by('-is_capitan', 'pk').values_list('player_id', flat=True)
            )
        initial = {
            f'players[{position}]': player_id for position, player_id in enumerate(existing_roster, start=1)
        }
        initial['coach'] = membership.coach_id
        form_action = reverse('edit_tournament_team', args=[tournament.pk, membership.pk])

    if request.method == "POST" and is_registration_opened:
        team_registration_form = RegistrationTeamForm(request.POST, tournament=tournament, membership=membership)
        if team_registration_form.is_valid():
            player_ids = list(reversed(team_registration_form.verified_player_ids))
            coach_id = team_registration_form.verified_coach_id
            if membership is None:
                team = Team.get_or_create_for_players(
                    player_ids, set_missing_captain=not can_manage_teams,
                )
                tournament.add_team(team, coach_id=coach_id)
                tournament.recalculate_power_on_registration()
                messages.success(request, _('Team registered.'), extra_tags='success')
                return redirect('tournament', id=tournament.pk)

            if not existing_roster or (
                player_ids[0] != existing_roster[0] or set(player_ids) != set(existing_roster)
            ):
                membership.team = Team.get_or_create_for_players(player_ids, set_missing_captain=False)
            membership.coach_id = coach_id
            membership.save(update_fields=['team', 'coach'])
            tournament.recalculate_power_for_current_state()
            messages.success(request, _('Registration updated.'))
            return redirect('tournament', id=tournament.pk)
    else:
        team_registration_form = RegistrationTeamForm(tournament=tournament, initial=initial)

    return render(request, 'register/team.html', {
        'tournament': tournament,
        'tournament_detail': _build_tournament_detail(tournament),
        'is_registration_opened': is_registration_opened,
        'team_registration_form': team_registration_form,
        'form_action': form_action,
        'editing_registration': membership is not None,
        'page_title': _("Edit registration") if membership else _("Team registration"),
    })


def register_player(request):
    player_registration_form = RegistrationPlayerForm(request=request)

    if request.method == "POST":
        player_registration_form = RegistrationPlayerForm(request.POST, request=request)
        if player_registration_form.is_valid():
            try:
                email = player_registration_form.cleaned_data.get('email') or ''
                password = player_registration_form.cleaned_data.get('password') or None
                with transaction.atomic():
                    user = User.objects.create_user(
                        username=generate_username(
                            player_registration_form.cleaned_data['name'],
                            player_registration_form.cleaned_data['surname'],
                        ),
                        email=email,
                        password=password,
                    )

                    player = Player(
                        user=user,
                        name=player_registration_form.cleaned_data['name'],
                        surname=player_registration_form.cleaned_data['surname'],
                        second_name=player_registration_form.cleaned_data.get('patronymic') or '',
                        birth_date=player_registration_form.cleaned_data['birth_date'],
                        country=player_registration_form.cleaned_data['country'],
                        gender=player_registration_form.cleaned_data['gender'],
                        licence_number=player_registration_form.cleaned_data.get('licence_number') or None,
                    )
                    player.save()

                    confirmation = None
                    if email:
                        confirmation = EmailConfirmation.objects.create(user=user, email=email)

                if confirmation:
                    send_confirmation_email(request, user, confirmation)
                    messages.success(
                        request,
                        _('Registration successful. Check your inbox to confirm your email.'),
                        extra_tags='success',
                    )
                else:
                    messages.success(request, _('Registration successful!'), extra_tags='success')

                return redirect('player', id=player.pk)
            except Exception as e:
                messages.error(request, str(e), extra_tags='danger')

    return render(request, 'register/player.html', {
        'player_registration_form': player_registration_form,
        'autocaptcha_public_key': get_autocaptcha_public_key(),
        'autocaptcha_action': AUTOCAPTCHA_ACTION,
        'page_title': _("Player registration"),
    })
