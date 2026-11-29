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
            shares = self.existing_shares(expense)
            self.initial.update(
                description=expense.description,
                amount=cents_to_input(expense.amount_cents),
                payer=expense.payer_id,
                split_type=expense.split_type,
            )
            self.initial.update(self.existing_initial(expense))
        else:
            self.initial.update(
                date=timezone.localdate(),
                payer=actor.pk if actor.pk in member_ids else None,
                split_type=splits.EQUAL,
            )
            if "clear_receipt" in self.fields:
                del self.fields["clear_receipt"]

        for user in self.members:
            share = shares.get(user.pk)  # (amount_cents, weight) or None
            in_split = share is not None if expense else True
            self.fields[f"in_{user.pk}"] = forms.BooleanField(
                required=False, initial=in_split, label=user.name
            )
            self.fields[f"weight_{user.pk}"] = forms.IntegerField(
                required=False,
                min_value=0,
                max_value=1000,
                initial=(share[1] or 1) if share else (0 if expense else 1),
                widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
            )
            self.fields[f"exact_{user.pk}"] = forms.CharField(
                required=False,
                initial=cents_to_input(share[0]) if share else "",
                widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "0,00"}),
            )

    def existing_shares(self, expense):
        """{user_id: (amount_cents, weight)} for the object being edited."""
        return {s.user_id: (s.amount_cents, s.weight) for s in expense.shares.all()}

    def existing_initial(self, expense):
        return {"date": expense.date}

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


class RecurringExpenseForm(ExpenseForm):
    """The expense form with a day of the month instead of a date, and no receipt."""

    day_of_month = forms.IntegerField(
        label=_("Day of the month"),
        min_value=1,
        max_value=31,
        help_text=_("Day 31 falls on the last day of shorter months."),
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("date", "receipt", "clear_receipt"):
            self.fields.pop(name, None)
        self.fields["description"].widget.attrs["placeholder"] = _("e.g. Internet")
        if self.expense is None:
            self.initial.setdefault("day_of_month", 1)

    def existing_shares(self, recurring):
        split = recurring.split_for_service()
        try:
            amounts = splits.compute_shares(
                recurring.split_type, recurring.amount_cents, recurring.payer_id, split
            )
        except splits.SplitError:
            amounts = {}
        weights = split if recurring.split_type == splits.SHARES else {}
        return {uid: (cents, weights.get(uid)) for uid, cents in amounts.items()}

    def existing_initial(self, recurring):
        return {"day_of_month": recurring.day_of_month}


class SettlementForm(forms.Form):
    """Record a payment. The settle-up page pre-fills it from a suggestion."""

    from_user = forms.ModelChoiceField(label=_("From"), queryset=None, empty_label=None)
    to_user = forms.ModelChoiceField(label=_("To"), queryset=None, empty_label=None)
    amount = forms.CharField(
        label=_("Amount (€)"),
        widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "12,50"}),
    )

    def __init__(self, *args, people, **kwargs):
        super().__init__(*args, **kwargs)
        ids = [u.pk for u in people]
        for name in ("from_user", "to_user"):
            self.fields[name].queryset = get_user_model().objects.filter(pk__in=ids)

    def clean_amount(self):
        try:
            return parse_euro(self.cleaned_data["amount"])
        except ValueError as exc:
            raise forms.ValidationError(str(exc)) from exc

    def clean(self):
        data = super().clean()
        if data.get("from_user") and data.get("from_user") == data.get("to_user"):
            raise forms.ValidationError(_("A payment needs two different people."))
        return data
