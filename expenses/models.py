import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    FileExtensionValidator,
    MaxValueValidator,
    MinValueValidator,
)
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from wgs.models import WG

from . import splits

RECEIPT_EXTENSIONS = ["jpg", "jpeg", "png", "webp", "heic", "pdf"]
# Vercel Functions accept request bodies up to 4.5 MB; keep the photo itself
# under 4 MB so the rest of the form fits.
RECEIPT_MAX_BYTES = 4 * 1024 * 1024


def receipt_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"receipts/{instance.wg_id}/{uuid.uuid4().hex}{ext}"


def validate_receipt_size(file):
    if file.size > RECEIPT_MAX_BYTES:
        raise ValidationError(_("Receipts can be at most 4 MB."))


class ExpenseQuerySet(models.QuerySet):
    def live(self):
        return self.filter(deleted_at__isnull=True)


class Expense(models.Model):
    class SplitType(models.TextChoices):
        EQUAL = splits.EQUAL, _("Equally")
        SHARES = splits.SHARES, _("By shares")
        EXACT = splits.EXACT, _("Exact amounts")

    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="expenses")
    payer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="paid_expenses"
    )
    amount_cents = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    description = models.CharField(_("description"), max_length=200)
    date = models.DateField(_("date"), default=timezone.localdate)
    split_type = models.CharField(
        max_length=10, choices=SplitType.choices, default=SplitType.EQUAL
    )
    receipt = models.FileField(
        _("receipt"),
        upload_to=receipt_path,
        blank=True,
        validators=[
            FileExtensionValidator(RECEIPT_EXTENSIONS),
            validate_receipt_size,
        ],
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Soft delete: deleted expenses drop out of balances but keep their history.
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Set when the monthly job created this expense from a RecurringExpense.
    recurring_source = models.ForeignKey(
        "RecurringExpense",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses",
    )
    # First day of the month this expense was created for.
    recurring_period = models.DateField(null=True, blank=True)

    objects = ExpenseQuerySet.as_manager()

    class Meta:
        ordering = ["-date", "-created_at"]
        indexes = [models.Index(fields=["wg", "deleted_at", "-date"])]
        constraints = [
            # The database itself makes the monthly job idempotent: one expense
            # per recurring cost per month, even if the job runs twice at once.
            # A deleted instance still counts, so deleting it doesn't make it come back.
            models.UniqueConstraint(
                fields=["recurring_source", "recurring_period"],
                name="one_expense_per_recurring_cost_and_month",
            )
        ]

    def __str__(self):
        return f"{self.description} ({self.amount_cents / 100:.2f} €)"

    def get_absolute_url(self):
        return reverse("expenses:detail", args=[self.wg_id, self.pk])

    @property
    def is_deleted(self):
        return self.deleted_at is not None


class ExpenseShare(models.Model):
    expense = models.ForeignKey(Expense, on_delete=models.CASCADE, related_name="shares")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="expense_shares"
    )
    amount_cents = models.PositiveIntegerField()
    # Only set for "by shares" splits, so the form can show the weights again.
    weight = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["expense", "user"], name="one_share_per_user")
        ]
        ordering = ["user__name"]

    def __str__(self):
        return f"{self.user}: {self.amount_cents / 100:.2f} €"


class ExpenseRevision(models.Model):
    """One entry in an expense's history, with a full snapshot after the change."""

    class Action(models.TextChoices):
        CREATED = "created", _("created")
        UPDATED = "updated", _("edited")
        DELETED = "deleted", _("deleted")

    expense = models.ForeignKey(Expense, on_delete=models.CASCADE, related_name="revisions")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    action = models.CharField(max_length=10, choices=Action.choices)
    created_at = models.DateTimeField(default=timezone.now)
    data = models.JSONField()

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.expense_id} {self.action} by {self.actor}"


class SettlementQuerySet(models.QuerySet):
    def live(self):
        return self.filter(deleted_at__isnull=True)


class Settlement(models.Model):
    """A bank transfer between flatmates, recorded in the app. It changes
    balances like an expense would: the sender's goes up, the receiver's down."""

    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="settlements")
    from_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="settlements_sent"
    )
    to_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="settlements_received"
    )
    amount_cents = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    paid_at = models.DateTimeField(default=timezone.now)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    objects = SettlementQuerySet.as_manager()

    class Meta:
        ordering = ["-paid_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(from_user=models.F("to_user")),
                name="settlement_between_two_people",
            )
        ]

    def __str__(self):
        return f"{self.from_user} → {self.to_user}: {self.amount_cents / 100:.2f} €"


class RecurringExpense(models.Model):
    """A monthly cost like internet or Rundfunkbeitrag. The scheduled job turns
    it into a normal Expense once per month on `day_of_month`."""

    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="recurring_expenses")
    payer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    description = models.CharField(_("description"), max_length=200)
    amount_cents = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    split_type = models.CharField(
        max_length=10, choices=Expense.SplitType.choices, default=Expense.SplitType.EQUAL
    )
    # Same shape as the `split` argument of splits.compute_shares, with string
    # keys because JSON has no integer keys.
    split = models.JSONField()
    day_of_month = models.PositiveSmallIntegerField(
        _("day of month"),
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text=_("Days after the end of a short month fall on its last day."),
    )
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Why the last run skipped this cost (e.g. the payer moved out), shown in the app.
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["day_of_month", "description"]

    def __str__(self):
        return f"{self.description} (day {self.day_of_month})"

    def split_for_service(self):
        """The stored split with integer user ids again."""
        if isinstance(self.split, list):
            return [int(uid) for uid in self.split]
        return {int(uid): int(v) for uid, v in self.split.items()}
