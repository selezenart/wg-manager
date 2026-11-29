# WG Manager

A web app for shared flats (WGs) in Germany: shared expenses settled with the
fewest bank transfers, a fair rotating Putzplan, and a shared shopping list.
Built with Django.

> Status: week 2 of 6. Accounts, WGs, invite links, expenses and balances work.
> Settle-up, Putzplan, shopping list and the REST API come next.

## Run it

With Docker (PostgreSQL included):

```bash
cp .env.example .env   # then set SECRET_KEY
docker compose up --build
```

Open http://localhost:8000. Create an admin with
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
