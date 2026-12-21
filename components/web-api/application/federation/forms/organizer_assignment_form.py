from django import forms
from django.utils.translation import gettext_lazy as _

from federation.forms.registration_team_form import player_select_choices
from federation.models.player import Player


class OrganizerAssignmentForm(forms.Form):
    organizer = forms.ModelChoiceField(label=_('Organizer'), queryset=Player.objects.none())

    def __init__(self, *args, tournament, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields['organizer']
        field.queryset = Player.objects.exclude(pk=tournament.main_organizer_id).filter(user__is_active=True)
        selected_id = self.data.get('organizer') if self.is_bound else None
        field.widget.choices = player_select_choices(selected_id)
