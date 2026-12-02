from django.contrib.auth.forms import PasswordChangeForm
from django.utils.translation import gettext_lazy as _


class AuthorizationProfileForm(PasswordChangeForm):

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self.fields['old_password'].label = _("Current password")
        self.fields['new_password1'].label = _("New password")
        self.fields['new_password2'].label = _("Repeat new password")
