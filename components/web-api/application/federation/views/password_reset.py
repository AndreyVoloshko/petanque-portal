from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.views import PasswordResetView
from django.utils.translation import gettext_lazy as _

from federation.models.email_confirmation import EmailConfirmation


class ConfirmedPasswordResetForm(PasswordResetForm):
    def __init__(self, *args, **kwargs):
        super(ConfirmedPasswordResetForm, self).__init__(*args, **kwargs)
        self.fields['email'].widget.attrs.update({
            'autocomplete': 'email',
            'placeholder': _('your.email@example.com'),
        })
        self.fields['email'].label = _('Email address')

    def get_users(self, email):
        UserModel = get_user_model()
        active_users = UserModel._default_manager.filter(email__iexact=email, is_active=True)
        for user in active_users:
            if not user.has_usable_password():
                continue
            if self._email_is_confirmed_or_legacy(user, email):
                yield user

    def _email_is_confirmed_or_legacy(self, user, email):
        try:
            confirmation = user.email_confirmation
        except EmailConfirmation.DoesNotExist:
            return True
        return confirmation.confirmed


class CustomPasswordResetView(PasswordResetView):
    form_class = ConfirmedPasswordResetForm

    def form_valid(self, form):
        email = form.cleaned_data['email']
        if not list(form.get_users(email)):
            form.add_error('email', _(
                'This email was not found in the system. You may not have added an email to your profile yet.'
            ))
            return self.form_invalid(form)
        return super(CustomPasswordResetView, self).form_valid(form)
