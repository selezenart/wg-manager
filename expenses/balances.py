"""Balances are never stored. They are computed from live expenses, their
shares and recorded settlements, so they cannot drift out of sync.

A positive balance means the WG owes that person money; negative means they owe.
"""

from dataclasses import dataclass

from django.contrib.auth import get_user_model
from django.db.models import Sum

from .models import Expense, ExpenseShare, Settlement


@dataclass(frozen=True)
class Balance:
    user: object
    cents: int
    is_member: bool


def balance_map(wg):
    """Return {user_id: cents} for everyone with expenses in the WG."""
    balances = {}
    paid = (
        Expense.objects.live()
        .filter(wg=wg)
        .values("payer_id")
        .annotate(total=Sum("amount_cents"))
    )
    for row in paid:
        balances[row["payer_id"]] = balances.get(row["payer_id"], 0) + row["total"]
    owed = (
        ExpenseShare.objects.filter(expense__wg=wg, expense__deleted_at__isnull=True)
        .values("user_id")
        .annotate(total=Sum("amount_cents"))
    )
    for row in owed:
        balances[row["user_id"]] = balances.get(row["user_id"], 0) - row["total"]
    # A transfer moves money from the sender (who owed) to the receiver (who was owed).
    sent = (
        Settlement.objects.live()
        .filter(wg=wg)
        .values("from_user_id", "to_user_id")
        .annotate(total=Sum("amount_cents"))
    )
    for row in sent:
        balances[row["from_user_id"]] = balances.get(row["from_user_id"], 0) + row["total"]
        balances[row["to_user_id"]] = balances.get(row["to_user_id"], 0) - row["total"]
    return balances


def wg_balances(wg):
    """Balances for all active members, plus former members who still have one."""
    amounts = balance_map(wg)
    member_ids = set(wg.memberships.active().values_list("user_id", flat=True))
    user_ids = member_ids | {uid for uid, c in amounts.items() if c != 0}
    users = get_user_model().objects.filter(pk__in=user_ids)
    rows = [Balance(u, amounts.get(u.pk, 0), u.pk in member_ids) for u in users]
    return sorted(rows, key=lambda b: (-b.cents, b.user.name))
