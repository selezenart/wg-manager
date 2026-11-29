"""Fair Putzplan rotation as pure functions.

Fairness is tracked as a *debt* per person, in tasks:

* Each week, every person who is present (a member, not marked away) is
  expected to do an equal part of that week's tasks: tasks / present people.
* Each task someone actually does lowers their debt by 1.

So a skipped task stays owed by the person who skipped it, whoever takes
over a task (a swap) gets the credit, nobody owes anything for weeks they
were away, and someone who moves in later starts at 0 instead of having to
catch up on weeks before they lived there. Fractions keep this exact.

Each week, tasks go to the present people with the highest debt, one task
per person before anyone gets a second.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from itertools import permutations


@dataclass
class Week:
    """What happened in one past week."""

    present: set
    task_count: int
    done_by: list = field(default_factory=list)  # one user id per task done


def compute_debts(weeks):
    """{user_id: Fraction} — positive means they owe tasks, negative means they
    did more than their share."""
    debt = defaultdict(Fraction)
    for week in weeks:
        if week.present and week.task_count:
            share = Fraction(week.task_count, len(week.present))
            for uid in week.present:
                debt[uid] += share
        for uid in week.done_by:
            debt[uid] -= 1
    return dict(debt)


MAX_EXHAUSTIVE = 8  # 8! = 40 320 orderings; more chores a week fall back to greedy


def pick_assignees(chore_ids, present, debts, last_done=None):
    """Assign each chore to a present person. Returns {chore_id: user_id}.

    Two steps, so fairness and variety don't fight each other:

    1. *Who* works this week: one slot per chore, each going to the person
       with the fewest slots so far, then the highest debt, then lowest id.
    2. *Which* chore each of them does: the arrangement where people get the
       chores they did longest ago (lowest sum of `last_done`), so everyone
       rotates through kitchen, bathroom and trash. Ties: first in sorted order.

    `last_done` maps (chore_id, user_id) → a number that grows with time,
    e.g. the week's ordinal. Never done counts as earliest.
    """
    chores = sorted(chore_ids)
    if not present or not chores:
        return {}
    last_done = last_done or {}
    debts = {uid: Fraction(debts.get(uid, 0)) for uid in present}
    given = dict.fromkeys(present, 0)

    workers = []
    for _ in chores:
        best = min(present, key=lambda uid: (given[uid], -debts[uid], uid))
        workers.append(best)
        given[best] += 1
        debts[best] -= 1

    def cost(order):
        return sum(last_done.get((c, u), -1) for c, u in zip(chores, order, strict=True))

    if len(chores) <= MAX_EXHAUSTIVE:
        best_order = min(sorted(set(permutations(workers))), key=cost)
    else:  # pragma: no cover - a WG with 9+ chores in one week
        best_order, left = [], list(workers)
        for c in chores:
            u = min(left, key=lambda u: (last_done.get((c, u), -1), u))
            best_order.append(u)
            left.remove(u)
    return dict(zip(chores, best_order, strict=True))
