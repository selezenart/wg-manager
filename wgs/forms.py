from django import forms

from .models import WG


class WGForm(forms.ModelForm):
    class Meta:
        model = WG
        fields = ["name"]
