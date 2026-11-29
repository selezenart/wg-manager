import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator, MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from wgs.models import WG

from . import splits

RECEIPT_EXTENSIONS = ["jpg", "jpeg", "png", "webp", "heic", "pdf"]
RECEIPT_MAX_BYTES = 5 * 1024 * 1024


def receipt_path(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"receipts/{instance.wg_id}/{uuid.uuid4().hex}{ext}"


def validate_receipt_size(file):
    if file.size > RECEIPT_MAX_BYTES:
        raise ValidationError(_("Receipts can be at most 5 MB."))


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

    objects = ExpenseQuerySet.as_manager()

    class Meta:
        ordering = ["-date", "-created_at"]
        indexes = [models.Index(fields=["wg", "deleted_at", "-date"])]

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
