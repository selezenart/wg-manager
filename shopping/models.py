from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from expenses.models import Expense
from wgs.models import WG


class ShoppingItem(models.Model):
    """One thing on the shared list. Life cycle: open → bought → billed
    (turned into an expense together with the rest of that shopping trip)."""

    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="shopping_items")
    name = models.CharField(_("item"), max_length=100)
    quantity = models.CharField(_("how much"), max_length=40, blank=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    added_at = models.DateTimeField(auto_now_add=True)
    bought_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    bought_at = models.DateTimeField(null=True, blank=True)
    expense = models.ForeignKey(
        Expense,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="shopping_items",
    )

    class Meta:
        ordering = ["added_at"]
        indexes = [models.Index(fields=["wg", "bought_at"])]

    def __str__(self):
        return f"{self.quantity} {self.name}".strip()

    @property
    def is_bought(self):
        return self.bought_at is not None

    @property
    def is_billed(self):
        return self.expense_id is not None
