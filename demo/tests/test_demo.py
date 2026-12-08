from datetime import date, timedelta

import pytest
from django.urls import reverse

from accounts.models import User
from chores.models import ChoreAssignment, week_start
from demo import services
from demo.services import DEMO_DOMAIN, demo_login_user, get_demo_wg, is_demo_user, reset_demo
from expenses import services as expense_services
from expenses.balances import balance_map
from expenses.models import Expense, ExpenseRevision, RecurringExpense, Settlement
from shopping.models import ShoppingItem
from wgs.models import WG

pytestmark = pytest.mark.django_db

TODAY = date(2026, 5, 20)  # a Wednesday


@pytest.fixture
def demo_wg():
    reset_demo(today=TODAY)
    return get_demo_wg()


@pytest.fixture
def anna(demo_wg):
    return User.objects.get(email=f"anna{DEMO_DOMAIN}")


@pytest.fixture
def demo_client(client, anna):
    client.force_login(anna)
    return client


def _demo_users():
    return User.objects.filter(email__endswith=DEMO_DOMAIN)


# --- reset_demo ----------------------------------------------------------------


def test_reset_builds_the_expected_content(demo_wg):
    result = reset_demo(today=TODAY)
    wg = get_demo_wg()
    assert wg.name == "Altbau (demo)"
    assert WG.objects.filter(created_by__email__endswith=DEMO_DOMAIN).count() == 1
    assert result["expenses"] == Expense.objects.filter(wg=wg).count() >= 10
    assert result["settlements"] == 1 and Settlement.objects.filter(wg=wg).count() == 1
    assert result["recurring"] == 2
    assert result["tasks"] == ChoreAssignment.objects.filter(wg=wg).count()
    assert result["items"] == 6
    assert wg.memberships.active().count() == 4
    assert not Expense.objects.filter(wg=wg).exclude(receipt="").exists()


def test_reset_content_details(demo_wg):
    expenses = Expense.objects.filter(wg=demo_wg)
    assert {e.split_type for e in expenses} == {"equal", "shares", "exact"}
    assert expenses.filter(deleted_at__isnull=False).count() == 1
    edited = ExpenseRevision.objects.filter(expense__wg=demo_wg, action="updated")
    assert edited.count() == 1
    assert RecurringExpense.objects.filter(wg=demo_wg).count() == 2
    assert expenses.filter(recurring_source__isnull=False).exists()
    items = ShoppingItem.objects.filter(wg=demo_wg)
    assert items.filter(bought_at__isnull=True).count() == 3
    assert items.filter(bought_at__isnull=False, expense__isnull=True).count() == 1
    assert items.filter(expense__isnull=False).count() == 2


def test_reset_chores(demo_wg):
    tasks = ChoreAssignment.objects.filter(wg=demo_wg)
    this_week = week_start(TODAY)
    assert tasks.filter(status="skipped").count() == 1
    assert tasks.filter(swapped_from__isnull=False).exists()
    assert tasks.filter(week=this_week, status="done").exists()
    assert tasks.filter(week=this_week, status="open").exists()
    assert not tasks.filter(week__lt=this_week, status="open").exists()
    assert tasks.filter(week__lt=this_week).values("week").distinct().count() == 5
    assert demo_wg.chores.filter(name="Fenster", frequency_weeks=4).exists()
    dora = User.objects.get(email=f"dora{DEMO_DOMAIN}")
    assert not tasks.filter(assignee=dora, week=this_week - timedelta(weeks=3)).exists()


def test_reset_invariants(demo_wg):
    balances = balance_map(demo_wg)
    assert sum(balances.values()) == 0
    assert any(balances.values())
    assert 2 <= len(expense_services.suggested_transfers(demo_wg)) <= 3
    for expense in Expense.objects.filter(wg=demo_wg, deleted_at__isnull=True):
        assert sum(s.amount_cents for s in expense.shares.all()) == expense.amount_cents


def test_reset_twice_keeps_one_wg_and_same_users(demo_wg):
    ids = set(_demo_users().values_list("pk", flat=True))
    reset_demo(today=TODAY)
    assert WG.objects.filter(created_by__email__endswith=DEMO_DOMAIN).count() == 1
    assert set(_demo_users().values_list("pk", flat=True)) == ids
    assert len(ids) == 4
    assert not any(u.has_usable_password() for u in _demo_users())


def test_reset_defaults_to_today(db):
    reset_demo()
    assert get_demo_wg().expenses.count() >= 10


def test_reset_works_early_in_the_year(db):
    assert reset_demo(today=date(2026, 1, 10))["expenses"] >= 10


def test_reset_leaves_real_users_alone(make_wg, demo_wg):
    wg, admin, _ = make_wg(members=1)
    expense_services.create_expense(
        wg=wg,
        actor=admin,
        payer=admin,
        description="Real",
        amount_cents=1000,
        date=TODAY,
        split_type="equal",
        split=[admin.pk],
    )
    real = User.objects.exclude(email__endswith=DEMO_DOMAIN)
    before = (real.count(), wg.expenses.count())
    reset_demo(today=TODAY)
    assert WG.objects.filter(pk=wg.pk).exists()
    assert (real.count(), wg.expenses.count()) == before


def test_demo_login_user_builds_demo_when_missing(db):
    assert get_demo_wg() is None
    user = demo_login_user()
    assert user.email == f"anna{DEMO_DOMAIN}"
    wg_id = get_demo_wg().pk
    demo_login_user()
    assert get_demo_wg().pk == wg_id


def test_is_demo_user(anna, make_user):
    assert is_demo_user(anna)
    assert not is_demo_user(make_user())
    assert not is_demo_user(None)
    assert services.DEMO_DOMAIN == "@demo.invalid"


# --- start view ------------------------------------------------------------------


def test_start_logs_in_as_anna(client, db):
    resp = client.post(reverse("demo-start"))
    wg = get_demo_wg()
    assert resp.status_code == 302
    assert resp.url == reverse("expenses:list", args=[wg.pk])
    assert client.get(resp.url).status_code == 200
    assert client.session["_auth_user_id"] == str(User.objects.get(email=f"anna{DEMO_DOMAIN}").pk)


def test_start_get_redirects_to_login(client, db):
    resp = client.get(reverse("demo-start"))
    assert resp.status_code == 302 and resp.url == reverse("login")


def test_start_replaces_a_real_login(client, make_user, db):
    real = make_user()
    client.force_login(real)
    client.post(reverse("demo-start"))
    assert client.session["_auth_user_id"] != str(real.pk)


def test_start_again_as_demo_user(demo_client):
    assert demo_client.post(reverse("demo-start")).status_code == 302


# --- read-only middleware --------------------------------------------------------


def _counts():
    return (
        Expense.objects.count(),
        Settlement.objects.count(),
        ShoppingItem.objects.count(),
        ChoreAssignment.objects.filter(status="done").count(),
        User.objects.count(),
    )


def test_blocked_posts_change_nothing(demo_client, demo_wg):
    before = _counts()
    task = ChoreAssignment.objects.filter(wg=demo_wg, status="open").first()
    urls = [
        reverse("expenses:create", args=[demo_wg.pk]),
        reverse("expenses:settlement_create", args=[demo_wg.pk]),
        reverse("chores:done", args=[demo_wg.pk, task.pk]),
        reverse("shopping:add", args=[demo_wg.pk]),
        reverse("account_delete"),
        reverse("wgs:invite_create", args=[demo_wg.pk]),
    ]
    for url in urls:
        resp = demo_client.post(url, {})
        assert resp.status_code == 302
        assert resp.url == reverse("expenses:list", args=[demo_wg.pk])
        page = demo_client.get(resp.url)
        assert "read-only demo" in page.content.decode()
    assert _counts() == before


def test_blocked_message_shows_once(demo_client, demo_wg):
    resp = demo_client.post(reverse("shopping:add", args=[demo_wg.pk]), {"name": "x"}, follow=True)
    assert "read-only demo" in resp.content.decode()
    again = demo_client.get(reverse("expenses:list", args=[demo_wg.pk]))
    assert "read-only demo" not in again.content.decode()


def test_blocked_post_goes_back_to_same_origin_referer(demo_client, demo_wg):
    back = reverse("shopping:list", args=[demo_wg.pk])
    resp = demo_client.post(
        reverse("shopping:add", args=[demo_wg.pk]), {}, HTTP_REFERER=f"http://testserver{back}"
    )
    assert resp.url == f"http://testserver{back}"


def test_blocked_post_ignores_foreign_referer(demo_client, demo_wg):
    resp = demo_client.post(
        reverse("shopping:add", args=[demo_wg.pk]), {}, HTTP_REFERER="https://evil.example/x"
    )
    assert resp.url == reverse("expenses:list", args=[demo_wg.pk])


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_api_writes_are_403_json(demo_client, demo_wg, method):
    resp = getattr(demo_client, method)(f"/api/wgs/{demo_wg.pk}/expenses/")
    assert resp.status_code == 403
    assert "read-only demo" in resp.json()["detail"]


def test_logout_and_set_language_allowed(demo_client, anna):
    resp = demo_client.post(reverse("set_language"), {"language": "de", "next": "/"})
    assert resp.status_code == 302
    anna.refresh_from_db()
    assert anna.language == "en"  # shared account: never stored
    assert demo_client.cookies["django_language"].value == "de"
    resp = demo_client.post(reverse("logout"))
    assert resp.status_code == 302
    assert "_auth_user_id" not in demo_client.session


def test_language_follows_cookie_not_stored_user_language(demo_client, demo_wg, anna):
    User.objects.filter(pk=anna.pk).update(language="de")
    demo_client.cookies["django_language"] = "en"
    body = demo_client.get(reverse("expenses:list", args=[demo_wg.pk])).content.decode()
    assert '<html lang="en">' in body


def test_set_language_still_saved_for_real_users(client, make_user):
    user = make_user()
    client.force_login(user)
    client.post(reverse("set_language"), {"language": "de", "next": "/"})
    user.refresh_from_db()
    assert user.language == "de"


def test_real_users_post_normally(client, make_wg):
    wg, admin, _ = make_wg()
    client.force_login(admin)
    resp = client.post(reverse("shopping:add", args=[wg.pk]), {"name": "Brot"})
    assert resp.status_code == 302
    assert ShoppingItem.objects.filter(wg=wg, name="Brot").exists()


# --- job endpoint, templates ------------------------------------------------------


def test_reset_job_endpoint(client, settings, db):
    settings.CRON_SECRET = "s3cret-token-for-tests"
    resp = client.post(
        reverse("run-job", args=["reset-demo"]),
        HTTP_AUTHORIZATION="Bearer s3cret-token-for-tests",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["job"] == "reset-demo" and body["result"]["expenses"] >= 10
    assert get_demo_wg() is not None


def test_login_page_has_demo_button(client, db):
    body = client.get(reverse("login")).content.decode()
    assert reverse("demo-start") in body
    assert "Try the demo" in body


def test_banner_only_for_demo_users(demo_client, demo_wg, client, make_wg):
    body = demo_client.get(reverse("expenses:list", args=[demo_wg.pk])).content.decode()
    assert "demo-banner" in body and "read-only" in body
    wg, admin, _ = make_wg()
    client.force_login(admin)
    assert "demo-banner" not in client.get(reverse("expenses:list", args=[wg.pk])).content.decode()
    client.logout()
    assert "demo-banner" not in client.get(reverse("login")).content.decode()


def test_demo_pages_render(demo_client, demo_wg):
    names = (
        "expenses:list",
        "expenses:settle",
        "expenses:recurring",
        "chores:plan",
        "shopping:list",
    )
    for name in names:
        assert demo_client.get(reverse(name, args=[demo_wg.pk])).status_code == 200
    assert demo_client.get(reverse("account_export")).status_code == 200


# --- squatting, locking, fallbacks ---------------------------------------------------

SIGNUP = {
    "name": "Mallory",
    "language": "en",
    "password1": "a-long-test-pass-123",
    "password2": "a-long-test-pass-123",
}


@pytest.mark.parametrize("email", ["anna@demo.invalid", "Mallory@Demo.Invalid"])
def test_signup_refuses_demo_addresses(client, db, email):
    resp = client.post(reverse("signup"), {**SIGNUP, "email": email})
    assert resp.status_code == 200
    assert "reserved" in resp.content.decode()
    assert not User.objects.filter(email__iexact=email).exists()


def test_signup_still_allows_smoke_domain(client, db):
    resp = client.post(reverse("signup"), {**SIGNUP, "email": "x@smoke.invalid"})
    assert resp.status_code == 302


def test_squatter_is_not_a_demo_user_and_their_wg_survives(demo_wg, make_user):
    from wgs.services import create_wg

    mallory = make_user(email="mallory@demo.invalid")
    assert not is_demo_user(mallory)
    squat = create_wg(user=mallory, name="Altbau (demo)")
    reset_demo(today=TODAY)
    assert WG.objects.filter(pk=squat.pk).exists()
    assert WG.objects.filter(name="Altbau (demo)").count() == 2


def test_real_users_wg_with_demo_name_survives(demo_wg, make_wg):
    wg, _admin, _ = make_wg(name="Altbau (demo)")
    reset_demo(today=TODAY)
    assert WG.objects.filter(pk=wg.pk).exists()


def test_real_user_who_joined_demo_wg_keeps_account(demo_wg, make_wg):
    from wgs.models import Membership

    own, visitor, _ = make_wg(name="Own flat")
    Membership.objects.create(user=visitor, wg=demo_wg)
    reset_demo(today=TODAY)
    assert User.objects.filter(pk=visitor.pk).exists()
    assert Membership.objects.filter(user=visitor, wg=own).exists()
    assert Membership.objects.filter(user=visitor).count() == 1
    assert not Membership.objects.filter(user=visitor, wg=get_demo_wg()).exists()


def test_takeover_of_squatted_address_warns(db, caplog):
    User.objects.create_user(email="ben@demo.invalid", name="Squat", password="pw-123456-x")
    with caplog.at_level("WARNING", logger="demo.services"):
        reset_demo(today=TODAY)
    assert "usable password" in caplog.text
    assert not User.objects.get(email="ben@demo.invalid").has_usable_password()


def test_start_without_demo_wg_falls_back(client, db, monkeypatch):
    anna = User.objects.create_user(email="anna@demo.invalid", name="Anna")
    monkeypatch.setattr("demo.views.get_demo_wg", lambda: None)
    monkeypatch.setattr("demo.views.demo_login_user", lambda: anna)
    resp = client.post(reverse("demo-start"))
    assert resp.url == reverse("wgs:list")


def test_postgres_lock_uses_advisory_lock(monkeypatch):
    calls = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params):
            calls.append((sql, params))

    monkeypatch.setattr(services.connection, "vendor", "postgresql", raising=False)
    monkeypatch.setattr(services.connection, "cursor", lambda: Cursor())
    services._lock()
    assert "pg_advisory_xact_lock" in calls[0][0]
