"""Account rules: export of a user's own data and account deletion."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop
from rest_framework.authtoken.models import Token

from chores.models import Absence, ChoreAssignment, week_start
from expenses.balances import balance_map
from expenses.models import (
    Expense,
    ExpenseRevision,
    ExpenseShare,
    RecurringExpense,
    Settlement,
)
from reminders.models import ReminderLog
from shopping.models import ShoppingItem
from wgs.models import WG, Membership
from wgs.services import leave_wg

# Stored in the database, so the untranslated text is kept (marked for translation).
DELETED_USER_NAME = gettext_noop("Deleted user")


def _iso(value):
    return value.isoformat() if value else None


def export_user_data(user):
    """Everything the user may download about themselves, as plain JSON types."""
    memberships = Membership.objects.filter(user=user).select_related("wg")
    expenses = (
        Expense.objects.filter(Q(payer=user) | Q(created_by=user))
        .select_related("wg")
        .distinct()
    )
    shares = ExpenseShare.objects.filter(user=user)
    settlements = Settlement.objects.filter(
        Q(from_user=user) | Q(to_user=user)
    ).select_related("wg", "from_user", "to_user")
    assignments = ChoreAssignment.objects.filter(
        Q(assignee=user) | Q(done_by=user)
    ).select_related("chore", "wg")
    items = ShoppingItem.objects.filter(Q(added_by=user) | Q(bought_by=user)).select_related(
        "wg"
    )
    recurring = (
        RecurringExpense.objects.filter(Q(payer=user) | Q(created_by=user))
        .select_related("wg")
        .distinct()
    )
    reminders = ReminderLog.objects.filter(user=user).select_related("wg")
    return {
        "profile": {
            "email": user.email,
            "name": user.name,
            "language": user.language,
            "date_joined": _iso(user.date_joined),
        },
        "memberships": [
            {
                "wg": m.wg.name,
                "role": m.role,
                "joined_at": _iso(m.joined_at),
                "left_at": _iso(m.left_at),
            }
            for m in memberships
        ],
        "expenses": [
            {
                "id": e.pk,
                "wg": e.wg.name,
                "description": e.description,
                "amount_cents": e.amount_cents,
                "date": _iso(e.date),
                "paid_by_me": e.payer_id == user.pk,
                "created_by_me": e.created_by_id == user.pk,
                "deleted": e.deleted_at is not None,
            }
            for e in expenses
        ],
        "expense_shares": [
            {"expense_id": s.expense_id, "amount_cents": s.amount_cents} for s in shares
        ],
        "settlements": [
            {
                "wg": s.wg.name,
                "from": s.from_user.name,
                "to": s.to_user.name,
                "amount_cents": s.amount_cents,
                "paid_at": _iso(s.paid_at),
                "undone": s.deleted_at is not None,
            }
            for s in settlements
        ],
        "chore_assignments": [
            {
                "wg": a.wg.name,
                "week": _iso(a.week),
                "chore": a.chore.name,
                "status": a.status,
                "assigned_to_me": a.assignee_id == user.pk,
                "done_by_me": a.done_by_id == user.pk,
            }
            for a in assignments
        ],
        "shopping_items": [
            {
                "wg": i.wg.name,
                "name": i.name,
                "quantity": i.quantity,
                "added_at": _iso(i.added_at),
                "added_by_me": i.added_by_id == user.pk,
                "bought_by_me": i.bought_by_id == user.pk,
                "bought_at": _iso(i.bought_at),
            }
            for i in items
        ],
        "recurring_costs": [
            {
                "wg": r.wg.name,
                "description": r.description,
                "amount_cents": r.amount_cents,
                "day_of_month": r.day_of_month,
                "active": r.active,
                "paid_by_me": r.payer_id == user.pk,
                "created_by_me": r.created_by_id == user.pk,
            }
            for r in recurring
        ],
        "reminders": [
            {
                "wg": r.wg.name,
                "kind": r.kind,
                "period": r.period,
                "sent_at": _iso(r.sent_at),
            }
            for r in reminders
        ],
    }


def wgs_with_open_balance(user):
    """WGs (active or former) in which the user's balance is not zero."""
    wg_ids = set(Membership.objects.filter(user=user).values_list("wg_id", flat=True))
    return [
        wg
        for wg in WG.objects.filter(pk__in=wg_ids).order_by("name")
        if balance_map(wg).get(user.pk, 0) != 0
    ]


def _scrub_history(user):
    """Replace the user's name in the JSON snapshots of expense history."""
    revisions = ExpenseRevision.objects.filter(
        Q(expense__payer=user) | Q(expense__shares__user=user)
    ).distinct()
    for revision in revisions:
        data = revision.data
        changed = False
        if data.get("payer_id") == user.pk:
            data["payer_name"] = DELETED_USER_NAME
            changed = True
        for share in data.get("shares", []):
            if share.get("user_id") == user.pk:
                share["name"] = DELETED_USER_NAME
                changed = True
        if changed:
            revision.data = data
            revision.save(update_fields=["data"])


@transaction.atomic
def delete_account(user):
    """Anonymise the user and remove them from all WGs.

    The row stays: expenses, shares and settlements point at it, and the
    flatmates' balances must stay right.
    """
    open_wgs = wgs_with_open_balance(user)
    if open_wgs:
        names = ", ".join(wg.name for wg in open_wgs)
        raise ValidationError(_("Settle up in %(wgs)s first.") % {"wgs": names})
    for membership in Membership.objects.active().filter(user=user).select_related("wg"):
        leave_wg(membership=membership)
    Absence.objects.filter(user=user, week__gte=week_start()).delete()
    Token.objects.filter(user=user).delete()
    _scrub_history(user)
    user.name = DELETED_USER_NAME
    user.email = f"deleted-{user.pk}@invalid.example"
    user.set_unusable_password()
    user.is_active = False
    user.language = user._meta.get_field("language").get_default()
    user.save()
    return user
