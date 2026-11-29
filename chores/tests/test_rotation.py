from fractions import Fraction

from hypothesis import given, settings
from hypothesis import strategies as st

from chores.rotation import Week, compute_debts, pick_assignees


def simulate(weeks, members_by_week, chores, skip=lambda w, c, u: False):
    """Run the rotation for several weeks; the assignee does each task unless
    `skip` says otherwise. Returns (history, done counts)."""
    history, last_done = [], {}
    done = {}
    for w in range(weeks):
        present = members_by_week(w)
        plan = pick_assignees(chores, present, compute_debts(history), last_done)
        week = Week(present=set(present), task_count=len(plan))
        for chore, uid in plan.items():
            if not skip(w, chore, uid):
                week.done_by.append(uid)
                done[uid] = done.get(uid, 0) + 1
                last_done[(chore, uid)] = w
        history.append(week)
    return history, done


def test_three_people_three_chores_rotate():
    plan_history = []
    history, last_done = [], {}
    for w in range(3):
        plan = pick_assignees([1, 2, 3], {10, 20, 30}, compute_debts(history), last_done)
        plan_history.append(plan)
        for chore, uid in plan.items():
            last_done[(chore, uid)] = w
        history.append(Week({10, 20, 30}, 3, list(plan.values())))
    # Everyone does one task a week, and each person gets each chore once in 3 weeks.
    for chore in (1, 2, 3):
        assert {p[chore] for p in plan_history} == {10, 20, 30}


def test_one_task_per_person_before_seconds():
    plan = pick_assignees([1, 2, 3, 4], {10, 20}, {})
    assert sorted(list(plan.values()).count(u) for u in (10, 20)) == [2, 2]


def test_nobody_present():
    assert pick_assignees([1, 2], set(), {}) == {}


def test_skip_keeps_debt_so_skipper_goes_first():
    # Week 1: 20 skipped their task. In week 2 with one task, 20 gets it.
    history = [Week({10, 20}, 2, [10])]
    assert compute_debts(history) == {10: 0, 20: 1}
    assert pick_assignees([1], {10, 20}, compute_debts(history)) == {1: 20}


def test_swap_credits_the_person_who_did_it():
    # 10 was planned for both tasks but 20 did one of them: equal again.
    history = [Week({10, 20}, 2, [10, 20])]
    assert compute_debts(history) == {10: 0, 20: 0}


def test_away_weeks_add_no_debt():
    # 20 was away in week 1: 10 did both tasks and owes nothing; 20 owes nothing either.
    history = [Week({10}, 2, [10, 10]), Week({10, 20}, 2, [10, 20])]
    assert compute_debts(history) == {10: 0, 20: 0}


def test_newcomer_starts_even():
    history = [Week({10, 20}, 2, [10, 20])] * 10 + [Week({10, 20, 30}, 3, [10, 20, 30])]
    debts = compute_debts(history)
    assert debts == {10: 0, 20: 0, 30: 0}


def test_long_run_is_fair_for_equal_presence():
    _, done = simulate(52, lambda w: {1, 2, 3}, chores=[100, 200])
    # 104 tasks for 3 people: everyone does 34 or 35.
    assert sorted(done.values()) == [34, 35, 35]


@settings(max_examples=60, deadline=None)
@given(
    n_people=st.integers(min_value=1, max_value=6),
    n_chores=st.integers(min_value=1, max_value=5),
    weeks=st.integers(min_value=1, max_value=40),
)
def test_property_everyone_present_stays_within_one_task(n_people, n_chores, weeks):
    people = set(range(1, n_people + 1))
    history, done = simulate(weeks, lambda w: people, list(range(n_chores)))
    counts = [done.get(u, 0) for u in people]
    assert max(counts) - min(counts) <= 1
    assert all(abs(d) < 1 for d in compute_debts(history).values())


@settings(max_examples=60, deadline=None)
@given(
    data=st.data(),
    n_people=st.integers(min_value=2, max_value=6),
    n_chores=st.integers(min_value=1, max_value=4),
    weeks=st.integers(min_value=5, max_value=40),
)
def test_property_debts_stay_small_with_absences_and_skips(data, n_people, n_chores, weeks):
    people = list(range(1, n_people + 1))
    away = data.draw(st.lists(st.sets(st.sampled_from(people)), min_size=weeks, max_size=weeks))
    skips = data.draw(st.sets(st.tuples(st.integers(0, weeks - 1), st.integers(0, n_chores - 1))))

    def present(w):
        here = set(people) - away[w]
        return here or {people[0]}

    history, _ = simulate(
        weeks, present, list(range(n_chores)), skip=lambda w, c, u: (w, c) in skips
    )
    debts = compute_debts(history)
    # Each skipped task adds exactly one task of debt in total; nothing is lost.
    skipped = sum(w.task_count - len(w.done_by) for w in history)
    assert sum(debts.values(), Fraction(0)) == skipped
    # Without skips nobody drifts far from their fair share, whatever the absences.
    if not skips:
        assert max(debts.values()) - min(debts.values()) <= 2
