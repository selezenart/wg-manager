"""Expenses, settlements and recurring costs.

Every expense change writes an ExpenseRevision.
"""

import calendar
import logging
from datetime import date as date_cls

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from wgs.services import get_active_membership

from . import splits
from .balances import balance_map
from .models import Expense, ExpenseRevision, ExpenseShare, RecurringExpense, Settlement
from .settle import settle

logger = logging.getLogger(__name__)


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
    *,
    wg,
    actor,
    payer,
    description,
    amount_cents,
    date,
    split_type,
    split,
    receipt=None,
    recurring_source=None,
    recurring_period=None,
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
        recurring_source=recurring_source,
        recurring_period=recurring_period,
    )
    if receipt:
        expense.receipt = receipt
    # The database enforces the recurring uniqueness constraint (see run_recurring_expenses).
    expense.full_clean(validate_constraints=False)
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


# --- settlements ---------------------------------------------------------------


def suggested_transfers(wg):
    """The shortest list of transfers that settles the WG, with User objects."""
    transfers = settle(balance_map(wg))
    ids = {t.from_id for t in transfers} | {t.to_id for t in transfers}
    users = get_user_model().objects.in_bulk(ids)
    return [
        {"from_user": users[t.from_id], "to_user": users[t.to_id], "cents": t.cents}
        for t in transfers
    ]


def _check_settlement_actor(wg, actor, from_user, to_user):
    membership = get_active_membership(actor, wg)
    if membership is None:
        raise PermissionDenied(_("Only WG members can record payments."))
    if actor.pk not in (from_user.pk, to_user.pk) and not membership.is_admin:
        raise PermissionDenied(
            _("Only the two people involved or a WG admin can record or undo this payment.")
        )


@transaction.atomic
def record_settlement(*, wg, actor, from_user, to_user, amount_cents):
    _check_settlement_actor(wg, actor, from_user, to_user)
    if from_user.pk == to_user.pk:
        raise ValidationError(_("A payment needs two different people."))
    if amount_cents <= 0:
        raise ValidationError(_("The amount must be more than 0."))
    # Former members can still pay or be paid, as long as they have a balance here.
    active = set(wg.memberships.active().values_list("user_id", flat=True))
    with_balance = {uid for uid, c in balance_map(wg).items() if c}
    if {from_user.pk, to_user.pk} - (active | with_balance):
        raise ValidationError(_("Both people must belong to this WG."))
    return Settlement.objects.create(
        wg=wg,
        from_user=from_user,
        to_user=to_user,
        amount_cents=amount_cents,
        created_by=actor,
    )


@transaction.atomic
def undo_settlement(*, settlement, actor):
    settlement = Settlement.objects.select_for_update().get(pk=settlement.pk)
    if settlement.deleted_at:
        return settlement
    _check_settlement_actor(settlement.wg, actor, settlement.from_user, settlement.to_user)
    settlement.deleted_at = timezone.now()
    settlement.deleted_by = actor
    settlement.save(update_fields=["deleted_at", "deleted_by"])
    return settlement


# --- recurring costs -----------------------------------------------------------


def _store_split(split):
    if isinstance(split, dict):
        return {str(uid): int(v) for uid, v in split.items()}
    return [int(uid) for uid in split]


def _validate_recurring(wg, payer, amount_cents, split_type, split):
    _check_people(wg, [payer.pk, *_split_user_ids(split)])
    try:
        splits.compute_shares(split_type, amount_cents, payer.pk, split)
    except splits.SplitError as exc:
        raise ValidationError(str(exc)) from exc


@transaction.atomic
def create_recurring(
    *, wg, actor, payer, description, amount_cents, split_type, split, day_of_month
):
    _check_actor(wg, actor)
    _validate_recurring(wg, payer, amount_cents, split_type, split)
    recurring = RecurringExpense(
        wg=wg,
        payer=payer,
        description=description,
        amount_cents=amount_cents,
        split_type=split_type,
        split=_store_split(split),
        day_of_month=day_of_month,
        created_by=actor,
    )
    recurring.full_clean()
    recurring.save()
    return recurring


@transaction.atomic
def update_recurring(
    *, recurring, actor, payer, description, amount_cents, split_type, split, day_of_month
):
    _check_actor(recurring.wg, actor)
    _validate_recurring(recurring.wg, payer, amount_cents, split_type, split)
    recurring.payer = payer
    recurring.description = description
    recurring.amount_cents = amount_cents
    recurring.split_type = split_type
    recurring.split = _store_split(split)
    recurring.day_of_month = day_of_month
    recurring.last_error = ""
    recurring.full_clean()
    recurring.save()
    return recurring


def set_recurring_active(*, recurring, actor, active):
    _check_actor(recurring.wg, actor)
    recurring.active = active
    if active:
        recurring.last_error = ""
    recurring.save(update_fields=["active", "last_error"])
    return recurring


def due_date(day_of_month, year, month):
    """Day 31 in a 30-day month (or day 30 in February) falls on the last day."""
    return date_cls(year, month, min(day_of_month, calendar.monthrange(year, month)[1]))


def _split_without_former_members(recurring, active_ids):
    split = recurring.split_for_service()
    if isinstance(split, list):
        kept = [uid for uid in split if uid in active_ids]
    else:
        kept = {uid: v for uid, v in split.items() if uid in active_ids}
        if recurring.split_type == splits.EXACT and len(kept) != len(split):
            # Exact amounts can't be redistributed automatically.
            raise ValidationError(
                _("Someone in this split moved out. Edit the amounts to continue.")
            )
    return kept


def _create_from_recurring(recurring, period, when):
    wg = recurring.wg
    active_ids = set(wg.memberships.active().values_list("user_id", flat=True))
    if recurring.payer_id not in active_ids:
        raise ValidationError(_("The payer moved out. Choose a new payer to continue."))
    split = _split_without_former_members(recurring, active_ids)
    return create_expense(
        wg=wg,
        actor=recurring.payer,
        payer=recurring.payer,
        description=recurring.description,
        amount_cents=recurring.amount_cents,
        date=when,
        split_type=recurring.split_type,
        split=split,
        recurring_source=recurring,
        recurring_period=period,
    )


def run_recurring_expenses(today=None):
    """Create this month's expense for every active recurring cost that is due.

    Safe to run any number of times: each cost is created at most once per
    month (a unique constraint backs this up if two runs overlap). If the job
    didn't run on the due day, the next run later in the month catches up.
    Costs that can't be created (payer moved out, …) are skipped and keep the
    reason in `last_error`, which the app shows.
    """
    today = today or timezone.localdate()
    period = today.replace(day=1)
    result = {"created": 0, "already": 0, "not_due": 0, "failed": 0}
    for recurring in RecurringExpense.objects.filter(active=True).select_related("wg", "payer"):
        when = due_date(recurring.day_of_month, today.year, today.month)
        if today < when:
            result["not_due"] += 1
            continue
        if Expense.objects.filter(recurring_source=recurring, recurring_period=period).exists():
            result["already"] += 1
            continue
        try:
            with transaction.atomic():
                _create_from_recurring(recurring, period, when)
        except IntegrityError:
            result["already"] += 1  # another run created it a moment ago
            continue
        except (ValidationError, PermissionDenied) as exc:
            message = "; ".join(getattr(exc, "messages", [str(exc)]))[:300]
            RecurringExpense.objects.filter(pk=recurring.pk).update(last_error=message)
            logger.warning("Recurring expense %s skipped: %s", recurring.pk, message)
            result["failed"] += 1
            continue
        if recurring.last_error:
            RecurringExpense.objects.filter(pk=recurring.pk).update(last_error="")
        result["created"] += 1
    return result
