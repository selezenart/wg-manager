from django import forms
from django.contrib.auth import get_user_model
from django.core.validators import FileExtensionValidator
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from . import splits
from .models import RECEIPT_EXTENSIONS, Expense, validate_receipt_size
from .money import cents_to_input, parse_euro


class ExpenseForm(forms.Form):
    """One form for all three split types.

    Each member gets three inputs: a checkbox (equal split), a weight (by
    shares) and an amount (exact). Only the inputs for the chosen split type
    are read; the page hides the others.
    """

    description = forms.CharField(
        label=_("What for?"),
        max_length=200,
        widget=forms.TextInput(attrs={"placeholder": _("e.g. Rewe groceries"), "autofocus": True}),
    )
    amount = forms.CharField(
        label=_("Amount (€)"),
        widget=forms.TextInput(
            attrs={"inputmode": "decimal", "autocomplete": "off", "placeholder": "12,50"}
        ),
    )
    date = forms.DateField(
        label=_("Date"),
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
    )
    payer = forms.ModelChoiceField(label=_("Paid by"), queryset=None, empty_label=None)
    split_type = forms.ChoiceField(
        label=_("Split"),
        choices=Expense.SplitType.choices,
        widget=forms.RadioSelect,
    )
    receipt = forms.FileField(
        label=_("Receipt photo"),
        required=False,
        validators=[FileExtensionValidator(RECEIPT_EXTENSIONS), validate_receipt_size],
        widget=forms.ClearableFileInput(attrs={"accept": "image/*,application/pdf"}),
    )
    clear_receipt = forms.BooleanField(label=_("Remove current receipt"), required=False)

    def __init__(self, *args, members, actor, expense=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.members = list(members)
        self.expense = expense
        member_ids = [u.pk for u in self.members]
        self.fields["payer"].queryset = get_user_model().objects.filter(pk__in=member_ids)

        shares = {}
        if expense is not None:
            shares = {s.user_id: s for s in expense.shares.all()}
            self.initial.update(
                description=expense.description,
                amount=cents_to_input(expense.amount_cents),
                date=expense.date,
                payer=expense.payer_id,
                split_type=expense.split_type,
            )
        else:
            self.initial.update(
                date=timezone.localdate(),
                payer=actor.pk if actor.pk in member_ids else None,
                split_type=splits.EQUAL,
            )
            del self.fields["clear_receipt"]

        for user in self.members:
            share = shares.get(user.pk)
            in_split = share is not None if expense else True
            self.fields[f"in_{user.pk}"] = forms.BooleanField(
                required=False, initial=in_split, label=user.name
            )
            self.fields[f"weight_{user.pk}"] = forms.IntegerField(
                required=False,
                min_value=0,
                max_value=1000,
                initial=(share.weight or 1) if share else (0 if expense else 1),
                widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
            )
            self.fields[f"exact_{user.pk}"] = forms.CharField(
                required=False,
                initial=cents_to_input(share.amount_cents) if share else "",
                widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "0,00"}),
            )

    def member_rows(self):
        return [
            {
                "user": u,
                "include": self[f"in_{u.pk}"],
                "weight": self[f"weight_{u.pk}"],
                "exact": self[f"exact_{u.pk}"],
            }
            for u in self.members
        ]

    def clean_amount(self):
        try:
            return parse_euro(self.cleaned_data["amount"])
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean(self):
        data = super().clean()
        split_type = data.get("split_type")
        if not split_type:
            return data

        if split_type == splits.EQUAL:
            split = [u.pk for u in self.members if data.get(f"in_{u.pk}")]
        elif split_type == splits.SHARES:
            split = {u.pk: data.get(f"weight_{u.pk}") or 0 for u in self.members}
        else:
            split = {}
            for u in self.members:
                raw = (data.get(f"exact_{u.pk}") or "").strip()
                if not raw:
                    continue
                try:
                    split[u.pk] = parse_euro(raw)
                except ValueError as exc:
                    self.add_error(f"exact_{u.pk}", str(exc))
        data["split"] = split

        total, payer = data.get("amount"), data.get("payer")
        if total and payer and not self.errors:
            try:
                splits.compute_shares(split_type, total, payer.pk, split)
            except splits.SplitError as exc:
                self.add_error("split_type", str(exc))
        return data
