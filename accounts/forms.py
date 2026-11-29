from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import User


class SignupForm(UserCreationForm):
    class Meta:
        model = User
        fields = ["email", "name", "language"]


class AdminUserChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = ["email", "name", "language"]
