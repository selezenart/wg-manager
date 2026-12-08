from django import forms
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.utils.translation import gettext_lazy as _

from demo.services import DEMO_DOMAIN

from .models import User


class SignupForm(UserCreationForm):
    class Meta:
        model = User
        fields = ["email", "name", "language"]

    def clean_email(self):
        email = self.cleaned_data["email"]
        if email.lower().endswith(DEMO_DOMAIN):
            raise forms.ValidationError(_("This address is reserved."))
        return email


class AdminUserChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = ["email", "name", "language"]


class DeleteAccountForm(forms.Form):
    password = forms.CharField(
        label=_("Your password"),
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError(_("The password is not correct."))
        return password
