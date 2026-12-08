"""Recruiter demo: a demo WG with realistic data, rebuilt every night.

Demo accounts are the four exact DEMO_EMAILS and have no usable password; the
only way in is the "Try the demo" button (demo.views.start). Everything is
built through the normal services, so all invariants hold.
"""

import logging
from datetime import datetime, time, timedelta

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.utils import timezone

from chores import services as chore_services
from chores.models import Absence, Chore, ChoreAssignment, week_start
from expenses import services as expense_services
from expenses.models import Expense, RecurringExpense
from expenses.splits import EQUAL, EXACT, SHARES
from shopping import services as shopping_services
from wgs.models import WG, Membership
from wgs.services import create_wg

logger = logging.getLogger(__name__)

DEMO_DOMAIN = "@demo.invalid"  # reserved: signup refuses it
DEMO_EMAILS = (
    "anna@demo.invalid",
    "ben@demo.invalid",
    "cem@demo.invalid",
    "dora@demo.invalid",
)
RESET_LOCK_ID = 7_426_001  # arbitrary fixed key for pg_advisory_xact_lock
DEMO_WG_NAME = "Altbau (demo)"
DEMO_PEOPLE = (
    ("anna", "Anna"),
    ("ben", "Ben"),
    ("cem", "Cem"),
    ("dora", "Dora"),
)
WEEKS_BACK = 5  # planned past weeks, plus the current one


def is_demo_user(user):
    return bool(getattr(user, "is_authenticated", False)) and user.email.lower() in DEMO_EMAILS


def _demo_wgs():
    # Exact accounts and the exact name: never a suffix match.
    return WG.objects.filter(created_by__email__in=DEMO_EMAILS, name=DEMO_WG_NAME)


def get_demo_wg():
    """The current demo WG, or None if it hasn't been built yet."""
    return _demo_wgs().order_by("-pk").first()


def _demo_users():
    User = get_user_model()
    users = {}
    for key, name in DEMO_PEOPLE:
        user, created = User.objects.get_or_create(
            email=f"{key}{DEMO_DOMAIN}", defaults={"name": name, "language": "en"}
        )
        if not created and user.has_usable_password():
            logger.warning("Taking over demo address %s, which had a usable password", user.email)
        if created or user.has_usable_password() or user.name != name or user.language != "en":
            user.set_unusable_password()
            user.name, user.language, user.is_active = name, "en", True
            user.save()
        users[key] = user
    return users


def _recurring_months(today):
    first = today.replace(day=1)
    for back in (2, 1, 0):
        month, year = first.month - back, first.year
        if month < 1:
            month, year = month + 12, year - 1
        yield year, month


def _build_expenses(wg, u, today):
    everyone = [u["anna"].pk, u["ben"].pk, u["cem"].pk, u["dora"].pk]

    def day(n):
        return today - timedelta(days=n)

    def add(payer, description, cents, when, split_type, split, **extra):
        return expense_services.create_expense(
            wg=wg,
            actor=u[payer],
            payer=u[payer],
            description=description,
            amount_cents=cents,
            date=when,
            split_type=split_type,
            split=split,
            **extra,
        )

    add("anna", "Rewe Wocheneinkauf", 8734, day(41), EQUAL, everyone)
    add(
        "ben",
        "Strom Abschlag",
        11400,
        day(37),
        SHARES,
        {u["anna"].pk: 2, u["ben"].pk: 1, u["cem"].pk: 1, u["dora"].pk: 1},
    )
    add("dora", "Drogerie dm", 2347, day(33), EQUAL, everyone)
    add(
        "cem",
        "Pizza night",
        6450,
        day(28),
        EXACT,
        {u["anna"].pk: 1500, u["ben"].pk: 1850, u["cem"].pk: 1600, u["dora"].pk: 1500},
    )
    wrong = add("anna", "Rewe Wocheneinkauf (doppelt erfasst)", 8734, day(27), EQUAL, everyone)
    add("anna", "Klopapier & Putzmittel", 1899, day(22), EQUAL, everyone)
    add(
        "anna",
        "Geburtstagsgeschenk für Dora",
        4500,
        day(19),
        EQUAL,
        [u["anna"].pk, u["ben"].pk, u["cem"].pk],
    )
    add("ben", "Rewe Wocheneinkauf", 6212, day(12), EQUAL, everyone)
    edited = add("cem", "Küchenrolle", 2000, day(9), EQUAL, everyone)
    add("dora", "Aldi Einkauf", 5480, day(5), EQUAL, everyone)

    expense_services.delete_expense(expense=wrong, actor=u["anna"])
    expense_services.update_expense(
        expense=edited,
        actor=u["cem"],
        payer=u["cem"],
        description="Küchenrolle & Spülmittel",
        amount_cents=2250,
        date=edited.date,
        split_type=EQUAL,
        split=everyone,
    )

    # Recurring costs, and the expenses they already created in the past weeks.
    monthly = (
        ("Internet (Vodafone)", "ben", 3999, 1),
        ("Rundfunkbeitrag", "cem", 1836, 15),
    )
    for description, payer, cents, due_day in monthly:
        recurring = expense_services.create_recurring(
            wg=wg,
            actor=u["anna"],
            payer=u[payer],
            description=description,
            amount_cents=cents,
            split_type=EQUAL,
            split=everyone,
            day_of_month=due_day,
        )
        for year, month in _recurring_months(today):
            when = expense_services.due_date(due_day, year, month)
            if day(WEEKS_BACK * 7 + 7) <= when <= today:
                add(
                    payer,
                    description,
                    cents,
                    when,
                    EQUAL,
                    everyone,
                    recurring_source=recurring,
                    recurring_period=when.replace(day=1),
                )


def _build_settlement(wg):
    """One recorded payment: half of the biggest suggested transfer."""
    transfers = expense_services.suggested_transfers(wg)
    if not transfers:
        return 0
    biggest = max(transfers, key=lambda t: t["cents"])
    expense_services.record_settlement(
        wg=wg,
        actor=biggest["from_user"],
        from_user=biggest["from_user"],
        to_user=biggest["to_user"],
        amount_cents=max(1, biggest["cents"] // 2),
    )
    return 1


def _build_chores(wg, u, today):
    this_week = week_start(today)
    first_week = this_week - timedelta(weeks=WEEKS_BACK)
    for name, every in (("Küche", 1), ("Bad", 1), ("Müll & Altglas", 1), ("Fenster", 4)):
        Chore.objects.create(wg=wg, name=name, frequency_weeks=every, start_week=first_week)
    # Dora was away three weeks ago.
    Absence.objects.create(wg=wg, user=u["dora"], week=this_week - timedelta(weeks=3))

    people = list(u.values())
    counter = 0
    for n in range(WEEKS_BACK + 1):
        week = first_week + timedelta(weeks=n)
        chore_services.ensure_week(wg, week)
        tasks = list(
            ChoreAssignment.objects.filter(wg=wg, week=week).order_by("chore__name")
        )
        for i, task in enumerate(tasks):
            counter += 1
            owner = next(p for p in people if p.pk == task.assignee_id)
            if week == this_week:
                if i == 0:  # this week: one task is done, the rest are open
                    chore_services.mark_done(assignment=task, actor=owner)
                continue
            if n == 2 and i == 1:
                chore_services.skip(assignment=task, actor=owner)
                continue
            if counter % 4 == 0:  # someone else did it: a swap
                owner = next(p for p in people if p.pk != task.assignee_id)
            chore_services.mark_done(assignment=task, actor=owner)
            done_on = week + timedelta(days=2 + i % 4)
            done_at = timezone.make_aware(datetime.combine(done_on, time(18, 30)))
            ChoreAssignment.objects.filter(pk=task.pk).update(done_at=done_at)
    return ChoreAssignment.objects.filter(wg=wg).count()


def _build_shopping(wg, u, today):
    add, bought = shopping_services.add_item, shopping_services.set_bought
    for name, qty, who in (
        ("Milch", "2 l", "ben"),
        ("Spülmaschinentabs", "", "anna"),
        ("Kaffee", "500 g", "cem"),
    ):
        add(wg=wg, actor=u[who], name=name, quantity=qty)
    item = add(wg=wg, actor=u["dora"], name="Toilettenpapier", quantity="16 Rollen")
    bought(item=item, actor=u["cem"], bought=True)
    trip = [
        add(wg=wg, actor=u["anna"], name="Nudeln", quantity="1 kg"),
        add(wg=wg, actor=u["ben"], name="Tomaten", quantity="6 Dosen"),
    ]
    for it in trip:
        bought(item=it, actor=u["anna"], bought=True)
    shopping_services.checkout(
        wg=wg,
        actor=u["anna"],
        item_ids=[it.pk for it in trip],
        amount_cents=1349,
        date=today - timedelta(days=2),
    )
    return wg.shopping_items.count()


def _lock():
    """Make two resets run one after the other (nightly job vs. first visit)."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [RESET_LOCK_ID])
    else:
        list(get_user_model().objects.select_for_update().filter(email__in=DEMO_EMAILS))


@transaction.atomic
def reset_demo(today=None):
    """Delete and rebuild the demo WG with data dated around `today`.
    Returns a dict of counts. Run nightly by the `reset-demo` schedule."""
    today = today or timezone.localdate()
    _lock()
    _demo_wgs().delete()
    users = _demo_users()

    wg = create_wg(user=users["anna"], name=DEMO_WG_NAME)
    for key in ("ben", "cem", "dora"):
        Membership.objects.create(user=users[key], wg=wg)
    # Long enough ago that every planned week counts them as living here.
    joined = datetime.combine(today - timedelta(weeks=WEEKS_BACK + 3), time(12, 0))
    Membership.objects.filter(wg=wg).update(joined_at=timezone.make_aware(joined))

    _build_expenses(wg, users, today)
    settlements = _build_settlement(wg)
    tasks = _build_chores(wg, users, today)
    items = _build_shopping(wg, users, today)
    return {
        "expenses": Expense.objects.filter(wg=wg).count(),
        "settlements": settlements,
        "recurring": RecurringExpense.objects.filter(wg=wg).count(),
        "tasks": tasks,
        "items": items,
    }


def demo_login_user():
    """The demo account a visitor is signed in as (creating the demo if missing)."""
    if get_demo_wg() is None:
        reset_demo()
    return get_user_model().objects.get(email=f"anna{DEMO_DOMAIN}")
