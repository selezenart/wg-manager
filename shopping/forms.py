from django import forms
from django.utils.translation import gettext_lazy as _

from expenses.money import parse_euro


class ItemForm(forms.Form):
    name = forms.CharField(
        label=_("Item"),
        max_length=100,
        widget=forms.TextInput(attrs={"placeholder": _("e.g. Hafermilch"), "autofocus": True}),
    )
    quantity = forms.CharField(
        label=_("How much"),
        max_length=40,
        required=False,
        widget=forms.TextInput(attrs={"placeholder": _("e.g. 2 l")}),
    )


class CheckoutForm(forms.Form):
    amount = forms.CharField(
        label=_("Total on the receipt (€)"),
        widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "23,80"}),
    )

    def clean_amount(self):
        try:
            return parse_euro(self.cleaned_data["amount"])
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc
