"""Create, edit and delete expenses. Every change writes an ExpenseRevision."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from wgs.services import get_active_membership

from . import splits
from .models import Expense, ExpenseRevision, ExpenseShare


def snapshot(expense):
    shares = list(expense.shares.select_related("user").order_by("user_id"))
    return {
        "description": expense.description,
        "amount_cents": expense.amount_cents,
        "date": expense.date.isoformat(),
        "payer_id": expense.payer_id,
        "payer_name": expense.payer.name,
        "split_type": expense.split_type,
        "receipt": bool(expense.receipt),
        "shares": [
            {
                "user_id": s.user_id,
                "name": s.user.name,
                "amount_cents": s.amount_cents,
                "weight": s.weight,
            }
            for s in shares
        ],
    }


def _check_actor(wg, actor):
    if get_active_membership(actor, wg) is None:
        raise PermissionDenied(_("Only WG members can change expenses."))


def _check_people(wg, user_ids, allowed_former=()):
    """Everyone in an expense must be an active member, except former members
    who were already part of the expense being edited."""
    active = set(wg.memberships.active().values_list("user_id", flat=True))
    unknown = set(user_ids) - active - set(allowed_former)
    if unknown:
        raise ValidationError(_("Everyone in an expense must be a member of the WG."))


def _write_shares(expense, split):
    try:
        amounts = splits.compute_shares(
            expense.split_type, expense.amount_cents, expense.payer_id, split
        )
    except splits.SplitError as exc:
        raise ValidationError(str(exc)) from exc
    weights = split if expense.split_type == splits.SHARES else {}
    expense.shares.all().delete()
    ExpenseShare.objects.bulk_create(
        ExpenseShare(
            expense=expense,
            user_id=uid,
            amount_cents=cents,
            weight=int(weights[uid]) if uid in weights else None,
        )
        for uid, cents in amounts.items()
    )


def _split_user_ids(split):
    return list(split.keys()) if isinstance(split, dict) else list(split)


def _record(expense, actor, action):
    ExpenseRevision.objects.create(
        expense=expense, actor=actor, action=action, data=snapshot(expense)
    )


@transaction.atomic
def create_expense(
    *, wg, actor, payer, description, amount_cents, date, split_type, split, receipt=None
):
    _check_actor(wg, actor)
    _check_people(wg, [payer.pk, *_split_user_ids(split)])
    expense = Expense(
        wg=wg,
        payer=payer,
        description=description,
        amount_cents=amount_cents,
        date=date,
        split_type=split_type,
        created_by=actor,
    )
    if receipt:
        expense.receipt = receipt
    expense.full_clean()
    expense.save()
    _write_shares(expense, split)
    _record(expense, actor, ExpenseRevision.Action.CREATED)
    return expense


@transaction.atomic
def update_expense(
    *,
    expense,
    actor,
    payer,
    description,
    amount_cents,
    date,
    split_type,
    split,
    receipt=None,
    clear_receipt=False,
):
    expense = Expense.objects.select_for_update().get(pk=expense.pk)
    if expense.is_deleted:
        raise ValidationError(_("This expense was deleted."))
    _check_actor(expense.wg, actor)
    previous = {expense.payer_id, *expense.shares.values_list("user_id", flat=True)}
    _check_people(expense.wg, [payer.pk, *_split_user_ids(split)], allowed_former=previous)

    expense.payer = payer
    expense.description = description
    expense.amount_cents = amount_cents
    expense.date = date
    expense.split_type = split_type
    if receipt:
        expense.receipt = receipt
    elif clear_receipt:
        expense.receipt = ""
    expense.full_clean()
    expense.save()
    _write_shares(expense, split)
    _record(expense, actor, ExpenseRevision.Action.UPDATED)
    return expense


@transaction.atomic
def delete_expense(*, expense, actor):
    expense = Expense.objects.select_for_update().get(pk=expense.pk)
    if expense.is_deleted:
        return expense
    _check_actor(expense.wg, actor)
    expense.deleted_at = timezone.now()
    expense.deleted_by = actor
    expense.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
    _record(expense, actor, ExpenseRevision.Action.DELETED)
    return expense
