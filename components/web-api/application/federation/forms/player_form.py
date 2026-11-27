from django import forms
from django.contrib.auth.models import User
from django.utils.translation import gettext_lazy as _

from federation.models.player import Player
from federation.utils.countries import get_ordered_country_choices


class PlayerForm(forms.ModelForm):
    email = forms.EmailField(label=_("Email address"), required=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['country'].choices = get_ordered_country_choices(
            current_country=str(self.instance.country),
        )
        birth_date = self.fields['birth_date']
        birth_date.input_formats = ['%d.%m.%Y', *birth_date.input_formats]

        try:
            self.fields['email'].initial = self.instance.user.email
        except User.DoesNotExist:
            pass

    def save(self, *args, **kwargs):
        user = self.instance.user
        user.email = self.cleaned_data['email']
        user.save()
        return super().save(*args, **kwargs)

    class Meta:
        model = Player
        fields = ('avatar',
                  'name',
                  'surname',
                  'second_name',
                  'birth_date',
                  'current_club',
                  'country',
                  'gender',
                  'facebook',
                  'twitter',
                  'instagram',
                  'website')
        labels = {
            "email": _("Email address"),
            "avatar": _("Avatar"),
            "name": _("First name"),
            "surname": _("Last name"),
            "second_name": _("Middle name"),
            "birth_date": _("Date of birth"),
            "current_club": _("Club"),
            "country": _("Country"),
            "gender": _("Gender"),
            "facebook": _("Facebook page"),
            "twitter": _("Twitter page"),
            "instagram": _("Instagram page"),
            "website": _("Personal website"),
        }
        widgets = {
            'birth_date': forms.DateInput(format='%d.%m.%Y'),
        }
        help_texts = {
            'birth_date': _("Use DD.MM.YYYY."),
        }
