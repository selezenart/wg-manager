# WG Manager

A web app for shared flats (WGs) in Germany: shared expenses settled with the
fewest bank transfers, a fair rotating Putzplan, monthly costs like internet
and Rundfunkbeitrag, and a shared shopping list. German and English.

**Live:** https://wg-manager-beta.vercel.app — click **Try the demo** on the
login page to look around a demo WG without signing up (read-only, rebuilt
every night). API docs: https://wg-manager-beta.vercel.app/api/docs/

Built with Django 5, PostgreSQL, Django REST Framework and server-rendered
templates; scheduled jobs run on Vercel Schedules (or Celery + Redis in
Docker). Tested with pytest and Hypothesis (97% coverage), CI on every push,
deployed on Vercel (Neon Postgres, private Vercel Blob for receipts), with a
self-hosted Docker Compose + Caddy setup as an alternative.

| Expenses and balances | Settle up with the fewest transfers |
|---|---|
| ![Expenses](docs/screenshots/expenses.jpg) | ![Settle up](docs/screenshots/settle-up.jpg) |
| **Fair Putzplan** | **Shopping list → expense in one step** |
| ![Putzplan](docs/screenshots/putzplan.jpg) | ![Shopping list](docs/screenshots/shopping.jpg) |

## What it does

- **Expenses:** split equally, by shares (2:1 for the bigger room) or by exact
  amounts; receipt photos; full edit history.
- **Settle up:** the shortest list of bank transfers that clears every debt,
  with one tap to record a payment.
- **Monthly costs:** internet, Rundfunkbeitrag and electricity are added
  automatically every month.
- **Putzplan:** a weekly rotation that stays fair when someone skips a task,
  swaps it or is away.
- **Shopping list:** tick items off in the shop, then turn them into one
  expense by typing the receipt total.
- **Reminders by e-mail:** this week's tasks on Mondays, and debts older than
  two weeks.
- **REST API** with OpenAPI docs, for everything above.
- **Privacy:** only your WG sees your data; download it as JSON or delete your
  account any time.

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

## Deploy

**Vercel** (how it runs now): Django runs as a Vercel Python function in
Frankfurt, PostgreSQL is Neon (Vercel Marketplace), receipts live in a
private Vercel Blob store, and Vercel Schedules calls the scheduled jobs
(`vercel.json`). Every push to `main` deploys; production builds run the
migrations over Neon's direct connection. Details and setup steps:
[`deploy/DEPLOY.md`](deploy/DEPLOY.md).

**Own server** (alternative): `docker-compose.prod.yml` runs the same app
with Caddy (automatic HTTPS), gunicorn, a Celery worker and beat,
PostgreSQL and Redis on one small VPS, with `deploy/deploy.sh` and a tested
nightly `deploy/backup.sh`.

Both share one implementation of the scheduled jobs: Vercel Schedules POSTs
to `/internal/jobs/<name>/` with a secret, Celery beat calls the same
functions in Docker. `/healthz` reports whether the app and database are up.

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

Internet, Rundfunkbeitrag and the like are `RecurringExpense`s. A job runs
every morning (Vercel Schedules on Vercel, Celery beat in Docker). The job is idempotent: a unique constraint on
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

## REST API

![API docs](docs/screenshots/api-docs.jpg)

Everything in the app is also available as JSON under `/api/`, documented with
OpenAPI at **`/api/docs/`** (Swagger UI) and `/api/schema/`. Log in with the
session, or get a token:

```bash
curl -X POST localhost:8000/api/auth/token/ -d username=anna@example.com -d password=...
curl -H "Authorization: Token <token>" localhost:8000/api/wgs/
```

Money is always integer `amount_cents`. Every endpoint lives under
`/api/wgs/{wg}/...` and answers 404 to anyone who isn't a member of that WG,
including when a member of one WG uses another WG's object ids; tests check
this for every endpoint that takes an id. User fields (payer, sender,
receiver) only accept people from that WG and give the same answer for "no
such user" and "user from another WG", so the API can't be used to find out
which user ids exist. Writes go through the same service functions as the web
pages, so the rules and the expense history are identical.

## Reminders

Two scheduled e-mails, each in the recipient's language:

- **Monday 08:00:** your Putzplan tasks for the week (not if you're away).
- **Daily 18:00:** if you've owed money for over 14 days and haven't paid
  anything in that time, a reminder with the transfer to make. At most once a
  week.

A `ReminderLog` row per person, WG and week (unique constraint) makes both
jobs safe to run twice; a failed send leaves no log row, so it's retried.

## Languages

German and English (`locale/de/`). Each user's language is saved on their
account and used for pages and e-mails. After changing strings:

```bash
python manage.py makemessages -l de --ignore=.venv --no-location
python manage.py compilemessages -l de --ignore=.venv   # needs GNU gettext
```

## Privacy

Only members of the same WG see its data. There are no ads, no tracking and
no analytics; the only cookies are the session, CSRF and language cookies.
Users can download all their data as JSON and delete their account. Deleting
is refused while they still owe or are owed money, so flatmates' balances stay
right. The account is then anonymised: name, e-mail and password are erased,
including in the expense history, while the shared expenses stay as
"Deleted user". The privacy page in the app (`/privacy/`) says exactly this.

