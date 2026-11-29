# WG Manager

A web app for shared flats (WGs) in Germany: shared expenses settled with the
fewest bank transfers, a fair rotating Putzplan, and a shared shopping list.
Built with Django.

> Status: week 4 of 6. Accounts, WGs, invite links, expenses, balances,
> settle-up, monthly costs, the Putzplan and the shopping list work.
> The REST API, reminders and German translation come next.

## Run it

With Docker (PostgreSQL included):

```bash
cp .env.example .env   # then set SECRET_KEY
docker compose up --build
```

Open http://localhost:8000 (if that port is taken, start with
`WEB_PORT=8001 docker compose up` and use 8001). Create an admin with
`docker compose exec web python manage.py createsuperuser`.

Without Docker (SQLite):

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

## Tests

```bash
pytest --cov
```

CI runs lint, a migrations check, the tests against PostgreSQL (coverage must
stay at or above 85%), `manage.py check --deploy`, and a Docker build.

## How access works

Every WG page goes through `wgs.permissions.membership_required`. It loads the
WG and the user's *active* membership; anyone else gets a 404, so WG ids don't
reveal which WGs exist. Admin-only actions (invites, removing members) return
403 for regular members. Business rules live in `wgs/services.py`, so views stay
thin and the rules are tested directly.

- A user can be in several WGs.
- Leaving keeps the membership row (with `left_at`), so past expenses still
  point at a real person. Rejoining creates a new membership.
- If the last admin leaves, the longest-standing member becomes admin.
- An invite is one reusable link, valid for 7 days. Creating a new link
  revokes the old one.

## How money works

- Every amount is an integer number of euro cents. Floats never touch money.
- An expense is split **equally**, **by shares** (e.g. 2:1 for a bigger room) or
  by **exact amounts**. The split math lives in `expenses/splits.py` as pure
  functions.
- Leftover cents (10,00 € split 3 ways) go to whoever has the largest
  fractional remainder; ties go to the payer first, then the lowest user id. So
  shares always add up to the total. Property-based tests (Hypothesis) check
  this for random totals and weights.
- Balances are never stored: `expenses/balances.py` computes them from live
  expenses, so they can't drift. A test adds hundreds of random expenses and
  checks that all balances still sum to exactly 0.
- Editing or deleting writes a full snapshot to the expense's history. Deleting
  is a soft delete: the expense drops out of balances but its history stays.
- Receipts are never public files. They are served only through a view that
  checks WG membership first.

## Settle up: fewest transfers

`expenses/settle.py` turns balances into bank transfers. Finding the truly
minimal number of transfers is NP-hard (it hides a subset-sum problem), so it
uses a greedy method that guarantees **at most n − 1 transfers** for n people
with a non-zero balance:

1. Pair people whose debts match exactly (one transfer closes two balances).
2. Then the person who owes the most pays the person owed the most, as much
   as possible. Every transfer closes at least one balance.

Ties go to the lowest user id, so the suggestion is stable. Property tests
check, for random balances, that paying the suggestions leaves every balance
at exactly 0 and nobody both pays and receives. Recorded payments
(`Settlement`) count towards balances and can be undone by the two people
involved or a WG admin.

## Monthly costs and background jobs

Internet, Rundfunkbeitrag and the like are `RecurringExpense`s. Celery beat
runs `expenses.tasks.create_recurring_expenses` every morning; a Celery worker
picks it up through Redis. The job is idempotent: a unique constraint on
(recurring cost, month) means running it twice, or two runs at once, still
creates one expense per month. If the server was down on the due day, the
next run that month catches up. Day 31 falls on the last day of shorter
months. When a cost can't be created (say the payer moved out) it is skipped
and the reason shows in the app.

Run the job by hand with:

```bash
python manage.py shell -c "from expenses.services import run_recurring_expenses; print(run_recurring_expenses())"
```

For a local demo WG with three flatmates: `python manage.py seed_demo` (DEBUG only).

## Putzplan: a fair rotation

`chores/rotation.py` tracks fairness as a **debt in tasks** per person. Each
week, everyone who is home owes an equal share of that week's tasks
(tasks ÷ people home); each task someone does lowers their debt by one. Exact
fractions, no rounding. That one rule covers the awkward cases:

- **Skipped** tasks stay owed by the person they were planned for, so they
  come round to them first next time.
- **Swaps**: whoever does the task gets the credit.
- **Away** weeks add nothing: mark yourself away and your open tasks move to
  the people at home, picked by the same rule.
- **New flatmates** start at zero instead of owing weeks before they moved in.

Planning a week happens in two steps so fairness and variety don't fight:
first decide *who* works (one slot per chore, highest debt first, one task each
before anyone gets a second), then *which* chore each does (the arrangement
where people get the chores they did longest ago, found by trying all of
them). Property tests check that with everyone home nobody is ever more than
one task ahead, that random absences keep debts within two tasks, and that
every skipped task is accounted for. Weeks are planned the first time
someone opens them; a unique constraint stops double-booking.

## Shopping list

Add items, tick them off in the shop, then turn the ticked items into one
expense (paid by you, split equally) by typing the total from the receipt.
