from django import forms
from federation.models.player import Player
from django.utils.translation import gettext_lazy as _

PLAYER_SEARCH_MINIMUM_INPUT_LENGTH = 2


def _widget_choices_for_selected_id(selected_id):
    choices = [('', '')]
    if not selected_id:
        return choices

    try:
        selected_player = Player.objects.get(pk=selected_id)
        choices.append((selected_player.pk, selected_player.get_name()))
    except (Player.DoesNotExist, ValueError, TypeError):
        choices.append((selected_id, selected_id))
    return choices


class RegistrationTeamForm(forms.Form):

    def __init__(self, *args, **kwargs):
        self.tournament = kwargs.pop('tournament')
        self.verified_player_ids = []
        self.verified_coach_id = None

        super(RegistrationTeamForm, self).__init__(*args, **kwargs)

        max_players = self.tournament.get_max_players_per_team()
        for i in range(max_players, 0, -1):
            field_name = 'players[%d]' % i
            label = _("Player %(number)s") % {'number': i}
            if max_players == 1:
                label = _("Participant")
            elif i == 1:
                label = _("%(player)s (Captain)") % {'player': label}
            elif i > self.tournament.number_of_players_in_team_min:
                label = _("%(player)s (Reserve)") % {'player': label}

            field = forms.CharField(
                widget=forms.Select(
                    attrs={
                        'class': 'player-autocomplete',
                        'data-minimum-input-length': PLAYER_SEARCH_MINIMUM_INPUT_LENGTH,
                        'data-placeholder': _("Search athlete by first or last name"),
                    },
                ),
                label=label,
                required=(i <= self.tournament.number_of_players_in_team_min),
            )
            selected_player_id = None
            if self.is_bound:
                selected_player_id = self.data.get(field_name)
            elif self.initial.get(field_name):
                selected_player_id = self.initial.get(field_name)

            field.widget.choices = _widget_choices_for_selected_id(selected_player_id)

            self.fields[field_name] = field

        self.fields['coach'] = forms.CharField(
            widget=forms.Select(
                attrs={
                    'class': 'player-autocomplete',
                    'data-minimum-input-length': PLAYER_SEARCH_MINIMUM_INPUT_LENGTH,
                    'data-placeholder': _("Search coach by first or last name"),
                },
            ),
            label=_("Coach"),
            required=False,
        )
        selected_coach_id = None
        if self.is_bound:
            selected_coach_id = self.data.get('coach')
        elif self.initial.get('coach'):
            selected_coach_id = self.initial.get('coach')

        self.fields['coach'].widget.choices = _widget_choices_for_selected_id(selected_coach_id)

    def ordered_player_fields(self):
        return [
            self['players[%d]' % i]
            for i in range(1, self.tournament.get_max_players_per_team() + 1)
        ]

    def is_valid(self):
        # run the parent validation first
        valid = super(RegistrationTeamForm, self).is_valid()

        # we're done now if not valid
        if not valid:
            return valid

        # check players
        self.verified_player_ids = []
        for field in reversed(self.ordered_player_fields()):
            player_id = self.cleaned_data[field.name]
            if not player_id:
                continue
            try:
                player = Player.objects.get(pk=player_id)
            except (Player.DoesNotExist, ValueError, TypeError):
                self.add_error(field.name, _('Player with number %(player_id)s does not exist') % {'player_id': player_id})
                return False

            user_team = self.tournament.get_team_which_contains_player(player)
            if user_team:
                self.add_error(
                    field.name,
                    _('Player %(player)s is already registered for the tournament in team %(team)s') % {
                        'player': player.get_name(),
                        'team': user_team.team.get_short_name(),
                    }
                )
                return False

            self.verified_player_ids.append(player.pk)

        self.verified_coach_id = None
        coach_id = self.cleaned_data.get('coach')
        if coach_id:
            try:
                coach = Player.objects.get(pk=coach_id)
            except (Player.DoesNotExist, ValueError, TypeError):
                self.add_error('coach', _('Coach with number %(coach_id)s does not exist') % {'coach_id': coach_id})
                return False
            self.verified_coach_id = coach.pk

        return True
