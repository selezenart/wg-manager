from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Chore


class ChoreForm(forms.ModelForm):
    frequency_weeks = forms.TypedChoiceField(
        label=_("How often"),
        coerce=int,
        choices=[
            (1, _("Every week")),
            (2, _("Every 2 weeks")),
            (3, _("Every 3 weeks")),
            (4, _("Every 4 weeks")),
        ],
    )

    class Meta:
        model = Chore
        fields = ["name", "frequency_weeks"]
        widgets = {"name": forms.TextInput(attrs={"placeholder": _("e.g. Bathroom")})}
