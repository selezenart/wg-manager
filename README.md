# WG Manager

A web app for shared flats (WGs) in Germany: shared expenses settled with the
fewest bank transfers, a fair rotating Putzplan, and a shared shopping list.
Built with Django.

> Status: week 1 of 6. Accounts, WGs, memberships and invite links work.
> Expenses, settle-up, Putzplan, shopping list and the REST API come next.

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
