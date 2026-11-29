"""Putzplan: planning weeks, marking tasks, swaps, skips and absences.

The fairness rules live in rotation.py; this module turns the database into
the inputs those pure functions need.
"""

from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from wgs.models import Membership
from wgs.services import get_active_membership

from .models import Absence, Chore, ChoreAssignment, week_start
from .rotation import Week, compute_debts, pick_assignees


class _Presence:
    """Who lived in the WG and wasn't away, for any week. Loads data once."""

    def __init__(self, wg):
        self.memberships = list(
            Membership.objects.filter(wg=wg).values_list("user_id", "joined_at", "left_at")
        )
        self.away = defaultdict(set)
        for user_id, week in Absence.objects.filter(wg=wg).values_list("user_id", "week"):
            self.away[week].add(user_id)

    def __call__(self, week):
        week_end = week + timedelta(days=7)
        here = set()
        for user_id, joined_at, left_at in self.memberships:
            joined = timezone.localdate(joined_at)
            left = timezone.localdate(left_at) if left_at else None
            if joined < week_end and (left is None or left > week):
                here.add(user_id)
        return here - self.away[week]


def _history(wg, before_week, presence):
    by_week = defaultdict(list)
    for week, status, done_by in ChoreAssignment.objects.filter(
        wg=wg, week__lt=before_week
    ).values_list("week", "status", "done_by_id"):
        by_week[week].append(done_by if status == ChoreAssignment.Status.DONE else None)
    return [
        Week(
            present=presence(week),
            task_count=len(entries),
            done_by=[uid for uid in entries if uid is not None],
        )
        for week, entries in sorted(by_week.items())
    ]


def debts(wg, before_week=None):
    """{user_id: Fraction} from all fully planned weeks before `before_week`."""
    before_week = before_week or week_start()
    return compute_debts(_history(wg, before_week, _Presence(wg)))


def _last_done(wg):
    result = {}
    for chore_id, user_id, week in ChoreAssignment.objects.filter(
        wg=wg, status=ChoreAssignment.Status.DONE
    ).values_list("chore_id", "done_by_id", "week"):
        key = (chore_id, user_id)
        result[key] = max(result.get(key, 0), week.toordinal())
    return result


def ensure_week(wg, week):
    """Create the plan for `week` if any due chore has no assignment yet.

    Safe to call on every page view: existing assignments are left alone,
    and a unique constraint stops two simultaneous calls double-booking.
    """
    week = week_start(week)
    due = [c for c in Chore.objects.filter(wg=wg, active=True) if c.is_due(week)]
    existing = ChoreAssignment.objects.filter(wg=wg, week=week)
    planned = set(existing.values_list("chore_id", flat=True))
    missing = [c.pk for c in due if c.pk not in planned]
    if not missing:
        return
    presence = _Presence(wg)
    present = presence(week)
    if not present:
        return
    current = compute_debts(_history(wg, week, presence))
    for user_id in existing.values_list("assignee_id", flat=True):
        current[user_id] = current.get(user_id, 0) - 1  # already has a task this week
    plan = pick_assignees(missing, present, current, _last_done(wg))
    for chore_id, user_id in plan.items():
        try:
            with transaction.atomic():
                ChoreAssignment.objects.create(
                    chore_id=chore_id, wg=wg, week=week, assignee_id=user_id
                )
        except IntegrityError:
            pass  # planned by a parallel request a moment ago


def _membership_or_deny(wg, actor):
    membership = get_active_membership(actor, wg)
    if membership is None:
        raise PermissionDenied(_("Only WG members can change the Putzplan."))
    return membership


@transaction.atomic
def mark_done(*, assignment, actor):
    """Anyone in the WG can mark a task done. If it wasn't theirs, they took
    it over: the credit goes to them and the planned person stays on record."""
    assignment = ChoreAssignment.objects.select_for_update().get(pk=assignment.pk)
    _membership_or_deny(assignment.wg, actor)
    if assignment.status == ChoreAssignment.Status.DONE:
        return assignment
    if assignment.assignee_id != actor.pk:
        assignment.swapped_from_id = assignment.assignee_id
        assignment.assignee = actor
    assignment.status = ChoreAssignment.Status.DONE
    assignment.done_by = actor
    assignment.done_at = timezone.now()
    assignment.save()
    return assignment


@transaction.atomic
def take_over(*, assignment, actor):
    """Swap: someone else will do this open task instead."""
    assignment = ChoreAssignment.objects.select_for_update().get(pk=assignment.pk)
    _membership_or_deny(assignment.wg, actor)
    if assignment.status != ChoreAssignment.Status.OPEN:
        raise ValidationError(_("Only open tasks can be taken over."))
    if assignment.assignee_id == actor.pk:
        return assignment
    assignment.swapped_from_id = assignment.assignee_id
    assignment.assignee = actor
    assignment.save(update_fields=["swapped_from", "assignee"])
    return assignment


@transaction.atomic
def skip(*, assignment, actor):
    """Nobody does it this week. It stays owed by the person it was planned for."""
    assignment = ChoreAssignment.objects.select_for_update().get(pk=assignment.pk)
    membership = _membership_or_deny(assignment.wg, actor)
    if actor.pk != assignment.assignee_id and not membership.is_admin:
        raise PermissionDenied(_("Only the person it's planned for or an admin can skip it."))
    if assignment.status != ChoreAssignment.Status.OPEN:
        raise ValidationError(_("Only open tasks can be skipped."))
    assignment.status = ChoreAssignment.Status.SKIPPED
    assignment.save(update_fields=["status"])
    return assignment


@transaction.atomic
def reopen(*, assignment, actor):
    """Undo 'done' or 'skipped' (e.g. tapped by mistake)."""
    assignment = ChoreAssignment.objects.select_for_update().get(pk=assignment.pk)
    membership = _membership_or_deny(assignment.wg, actor)
    allowed = {assignment.assignee_id, assignment.done_by_id}
    if actor.pk not in allowed and not membership.is_admin:
        raise PermissionDenied(_("Only the person involved or an admin can undo this."))
    if assignment.swapped_from_id and assignment.status == ChoreAssignment.Status.DONE:
        # It was taken over by marking it done: give it back.
        assignment.assignee_id = assignment.swapped_from_id
        assignment.swapped_from = None
    assignment.status = ChoreAssignment.Status.OPEN
    assignment.done_by = None
    assignment.done_at = None
    assignment.save()
    return assignment


@transaction.atomic
def set_away(*, wg, actor, week, away):
    """Mark yourself away for a week. Your open tasks that week move to the
    people who are home, chosen by the same fairness rules."""
    _membership_or_deny(wg, actor)
    week = week_start(week)
    if week < week_start():
        raise ValidationError(_("You can't change past weeks."))
    if not away:
        Absence.objects.filter(wg=wg, user=actor, week=week).delete()
        return
    Absence.objects.get_or_create(wg=wg, user=actor, week=week)
    mine = list(
        ChoreAssignment.objects.select_for_update().filter(
            wg=wg, week=week, assignee=actor, status=ChoreAssignment.Status.OPEN
        )
    )
    if not mine:
        return
    presence = _Presence(wg)
    others = presence(week)
    if not others:
        return  # nobody home: the tasks stay where they are
    current = compute_debts(_history(wg, week, presence))
    for user_id in ChoreAssignment.objects.filter(wg=wg, week=week).exclude(
        pk__in=[a.pk for a in mine]
    ).values_list("assignee_id", flat=True):
        current[user_id] = current.get(user_id, 0) - 1
    plan = pick_assignees([a.chore_id for a in mine], others, current, _last_done(wg))
    for a in mine:
        a.swapped_from = actor
        a.assignee_id = plan[a.chore_id]
        a.save(update_fields=["swapped_from", "assignee"])


def create_chore(*, wg, actor, name, frequency_weeks):
    _membership_or_deny(wg, actor)
    chore = Chore(wg=wg, name=name, frequency_weeks=frequency_weeks)
    chore.full_clean()
    chore.save()
    return chore


@transaction.atomic
def set_chore_active(*, chore, actor, active):
    """Archive or restore a chore. Archiving removes its open tasks from
    this week on; past weeks stay as they were."""
    _membership_or_deny(chore.wg, actor)
    chore.active = active
    chore.save(update_fields=["active"])
    if not active:
        ChoreAssignment.objects.filter(
            chore=chore, week__gte=week_start(), status=ChoreAssignment.Status.OPEN
        ).delete()
    return chore
