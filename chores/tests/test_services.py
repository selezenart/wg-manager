from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from chores import services
from chores.models import Absence, Chore, ChoreAssignment
from wgs import services as wg_services
from wgs.models import Membership

from .conftest import THIS_WEEK, weeks_ago

pytestmark = pytest.mark.django_db


def chores(wg, *names, freq=1, start=None):
    return [
        Chore.objects.create(wg=wg, name=n, frequency_weeks=freq, start_week=start or weeks_ago(52))
        for n in names
    ]


def plan(wg, week):
    services.ensure_week(wg, week)
    return {
        a.chore.name: a
        for a in ChoreAssignment.objects.filter(wg=wg, week=week).select_related("chore")
    }


def do_all(week_plan):
    for a in week_plan.values():
        services.mark_done(assignment=a, actor=a.assignee)


def test_everyone_gets_one_task(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    week = plan(wg, THIS_WEEK)
    assert {a.assignee for a in week.values()} == {anna, ben, cem}


def test_planning_twice_changes_nothing(flat):
    wg, *_ = flat
    chores(wg, "Bad", "Küche")
    first = {k: a.assignee_id for k, a in plan(wg, THIS_WEEK).items()}
    second = {k: a.assignee_id for k, a in plan(wg, THIS_WEEK).items()}
    assert first == second
    assert ChoreAssignment.objects.count() == 2


def test_chores_rotate_over_three_weeks(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    seen = {"Bad": set(), "Küche": set(), "Müll": set()}
    for n in (2, 1, 0):
        week = plan(wg, weeks_ago(n))
        for name, a in week.items():
            seen[name].add(a.assignee_id)
        do_all(week)
    assert all(people == {anna.pk, ben.pk, cem.pk} for people in seen.values())


def test_every_other_week(flat):
    wg, *_ = flat
    chores(wg, "Fenster", freq=2, start=THIS_WEEK)
    assert len(plan(wg, THIS_WEEK)) == 1
    assert len(plan(wg, THIS_WEEK + timedelta(weeks=1))) == 0
    assert len(plan(wg, THIS_WEEK + timedelta(weeks=2))) == 1


def test_skipper_gets_it_next_week(flat):
    wg, anna, ben, cem = flat
    Membership.objects.filter(user=cem).update(left_at=timezone.now() - timedelta(days=300))
    chores(wg, "Bad")
    week1 = plan(wg, weeks_ago(2))["Bad"]
    services.skip(assignment=week1, actor=week1.assignee)
    week2 = plan(wg, weeks_ago(1))["Bad"]
    assert week2.assignee == week1.assignee  # still owes it


def test_taking_over_moves_the_credit(flat):
    wg, anna, ben, _ = flat
    chores(wg, "Bad", "Küche", "Müll")
    week = plan(wg, weeks_ago(1))
    task = next(a for a in week.values() if a.assignee != anna)
    planned_for = task.assignee
    services.mark_done(assignment=week[next(k for k, a in week.items() if a.assignee == anna)],
                       actor=anna)  # her own task
    services.mark_done(assignment=task, actor=anna)  # and someone else's
    task.refresh_from_db()
    assert task.done_by == anna and task.assignee == anna and task.swapped_from == planned_for
    debts = services.debts(wg)
    assert debts[anna.pk] == -1  # did 1 extra
    assert debts[planned_for.pk] == 1  # still owes 1


def test_take_over_open_task(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    task = next(a for a in plan(wg, THIS_WEEK).values() if a.assignee != ben)
    original = task.assignee
    services.take_over(assignment=task, actor=ben)
    task.refresh_from_db()
    assert task.assignee == ben and task.swapped_from == original
    services.take_over(assignment=task, actor=ben)  # no-op when already yours


def test_cannot_take_over_done_task(flat):
    wg, anna, *_ = flat
    chores(wg, "Bad")
    task = plan(wg, THIS_WEEK)["Bad"]
    services.mark_done(assignment=task, actor=task.assignee)
    with pytest.raises(ValidationError):
        services.take_over(assignment=task, actor=anna)


def test_reopen_after_takeover_gives_it_back(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    task = next(a for a in plan(wg, THIS_WEEK).values() if a.assignee != anna)
    original = task.assignee
    services.mark_done(assignment=task, actor=anna)
    services.reopen(assignment=task, actor=anna)
    task.refresh_from_db()
    assert task.status == "open" and task.assignee == original and task.done_by is None


def test_only_assignee_or_admin_can_skip(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    week = plan(wg, THIS_WEEK)
    bens_task = next(a for a in week.values() if a.assignee == ben)
    with pytest.raises(PermissionDenied):
        services.skip(assignment=bens_task, actor=cem)
    services.skip(assignment=bens_task, actor=anna)  # admin
    with pytest.raises(ValidationError):
        services.skip(assignment=bens_task, actor=ben)  # not open any more


def test_bystander_cannot_reopen(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    week = plan(wg, THIS_WEEK)
    bens_task = next(a for a in week.values() if a.assignee == ben)
    services.mark_done(assignment=bens_task, actor=ben)
    with pytest.raises(PermissionDenied):
        services.reopen(assignment=bens_task, actor=cem)


def test_outsider_cannot_touch_plan(flat, make_user):
    wg, *_ = flat
    chores(wg, "Bad")
    task = plan(wg, THIS_WEEK)["Bad"]
    outsider = make_user()
    for action in (services.mark_done, services.take_over, services.skip, services.reopen):
        with pytest.raises(PermissionDenied):
            action(assignment=task, actor=outsider)
    with pytest.raises(PermissionDenied):
        services.set_away(wg=wg, actor=outsider, week=THIS_WEEK, away=True)
    with pytest.raises(PermissionDenied):
        services.create_chore(wg=wg, actor=outsider, name="x", frequency_weeks=1)


def test_away_moves_my_tasks_to_others(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    week = plan(wg, THIS_WEEK)
    services.set_away(wg=wg, actor=ben, week=THIS_WEEK, away=True)
    reassigned = ChoreAssignment.objects.filter(wg=wg, week=THIS_WEEK)
    assert ben.pk not in set(reassigned.values_list("assignee_id", flat=True))
    moved = reassigned.get(swapped_from=ben)
    assert moved.chore.name in week
    services.set_away(wg=wg, actor=ben, week=THIS_WEEK, away=False)
    assert not Absence.objects.exists()


def test_away_person_is_not_planned_and_owes_nothing(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche")
    services.set_away(wg=wg, actor=cem, week=THIS_WEEK, away=True)
    Absence.objects.create(wg=wg, user=cem, week=weeks_ago(1))
    do_all(plan(wg, weeks_ago(1)))
    week = plan(wg, THIS_WEEK)
    assert cem not in {a.assignee for a in week.values()}
    assert services.debts(wg).get(cem.pk, 0) == 0


def test_cannot_mark_past_weeks_away(flat):
    wg, anna, *_ = flat
    with pytest.raises(ValidationError):
        services.set_away(wg=wg, actor=anna, week=weeks_ago(1), away=True)


def test_away_with_nobody_home_keeps_tasks(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad")
    task = plan(wg, THIS_WEEK)["Bad"]
    for u in (anna, ben, cem):
        if u != task.assignee:
            Absence.objects.create(wg=wg, user=u, week=THIS_WEEK)
    services.set_away(wg=wg, actor=task.assignee, week=THIS_WEEK, away=True)
    task.refresh_from_db()
    assert task.swapped_from is None


def test_nobody_home_means_no_plan(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad")
    for u in (anna, ben, cem):
        Absence.objects.create(wg=wg, user=u, week=THIS_WEEK)
    assert plan(wg, THIS_WEEK) == {}


def test_former_members_not_planned(flat):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    wg_services.leave_wg(membership=Membership.objects.active().get(user=cem, wg=wg))
    Membership.objects.filter(user=cem).update(left_at=timezone.now() - timedelta(days=30))
    week = plan(wg, THIS_WEEK)
    assert cem not in {a.assignee for a in week.values()}


def test_newcomer_does_not_owe_old_weeks(flat, make_user):
    wg, anna, ben, cem = flat
    chores(wg, "Bad", "Küche", "Müll")
    for n in (3, 2, 1):
        do_all(plan(wg, weeks_ago(n)))
    dora = make_user(name="Dora")
    invite = wg_services.create_invite(membership=Membership.objects.get(user=anna, wg=wg))
    wg_services.accept_invite(user=dora, token=invite.token)
    assert services.debts(wg).get(dora.pk, 0) == 0


def test_archive_removes_open_tasks(flat):
    wg, anna, *_ = flat
    bad, kueche = chores(wg, "Bad", "Küche")
    plan(wg, THIS_WEEK)
    services.set_chore_active(chore=bad, actor=anna, active=False)
    assert set(ChoreAssignment.objects.values_list("chore__name", flat=True)) == {"Küche"}
    services.set_chore_active(chore=bad, actor=anna, active=True)
    assert "Bad" in plan(wg, THIS_WEEK)


def test_create_chore_validates(flat):
    wg, anna, *_ = flat
    with pytest.raises(ValidationError):
        services.create_chore(wg=wg, actor=anna, name="Bad", frequency_weeks=9)
    c = services.create_chore(wg=wg, actor=anna, name="Bad", frequency_weeks=1)
    assert c.start_week == THIS_WEEK
