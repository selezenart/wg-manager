import json
from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from rest_framework.authtoken.models import Token

from accounts import services
from chores.models import Absence, week_start
from expenses.balances import balance_map
from expenses.models import ExpenseRevision
from expenses.services import create_expense, record_settlement, update_expense
from reminders.models import ReminderLog
from wgs.models import Membership

pytestmark = pytest.mark.django_db

User = get_user_model()
PASSWORD = "test-pass-123"


def _expense(wg, payer, users, cents=3000, description="Strom"):
    return create_expense(
        wg=wg,
        actor=payer,
        payer=payer,
        description=description,
        amount_cents=cents,
        date=date(2026, 1, 5),
        split_type="equal",
        split=[u.pk for u in users],
    )


# --- privacy page ---------------------------------------------------------------


def test_privacy_is_public_and_shows_contact(client, settings):
    settings.PRIVACY_CONTACT_EMAIL = "privacy@wg.test"
    response = client.get(reverse("privacy"))
    assert response.status_code == 200
    assert "privacy@wg.test" in response.content.decode()


def test_footer_links(client, make_user):
    assert reverse("account_delete") not in client.get(reverse("privacy")).content.decode()
    client.force_login(make_user())
    html = client.get(reverse("privacy")).content.decode()
    assert reverse("account_export") in html
    assert reverse("account_delete") in html
    assert reverse("privacy") in html


# --- export ---------------------------------------------------------------------


def test_export_requires_login(client):
    for name in ("account_export", "account_delete"):
        response = client.get(reverse(name))
        assert response.status_code == 302
        assert response["Location"].startswith(reverse("login"))


def test_export_is_attachment_with_own_data(client, make_wg):
    wg, anna, (ben,) = make_wg(name="Altbau", members=1)
    _expense(wg, anna, [anna, ben])
    ReminderLog.objects.create(user=anna, wg=wg, kind="debt", period="2026-W01")
    client.force_login(anna)
    response = client.get(reverse("account_export"))
    assert response["Content-Type"].startswith("application/json")
    assert response["Content-Disposition"].startswith(
        'attachment; filename="wg-manager-data-'
    )
    assert response["Content-Disposition"].endswith('.json"')
    data = json.loads(response.content)
    assert data["profile"]["email"] == anna.email
    assert data["memberships"][0]["wg"] == "Altbau"
    assert data["memberships"][0]["role"] == "admin"
    assert data["expenses"][0]["amount_cents"] == 3000
    assert data["expenses"][0]["paid_by_me"] is True
    expense_id = data["expenses"][0]["id"]
    assert data["expense_shares"] == [{"expense_id": expense_id, "amount_cents": 1500}]
    assert data["reminders"][0]["period"] == "2026-W01"


def test_export_excludes_other_users_and_wgs(client, make_wg):
    wg, anna, (ben,) = make_wg(name="Altbau", members=1)
    _expense(wg, anna, [anna, ben], description="Gemeinsam")
    other_wg, other_admin, _ = make_wg(name="Fremd-WG")
    _expense(other_wg, other_admin, [other_admin], description="Geheim")
    client.force_login(ben)
    body = client.get(reverse("account_export")).content.decode()
    assert other_admin.email not in body
    assert "Fremd-WG" not in body
    assert "Geheim" not in body
    assert anna.email not in body
    data = json.loads(body)
    # Ben paid nothing and created nothing; only his own share is listed.
    assert data["expenses"] == []
    assert len(data["expense_shares"]) == 1


def test_export_settlements(make_wg):
    wg, anna, (ben,) = make_wg(members=1)
    _expense(wg, anna, [anna, ben])
    record_settlement(wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=1500)
    data = services.export_user_data(ben)
    assert data["settlements"][0]["amount_cents"] == 1500
    assert data["settlements"][0]["undone"] is False
    assert "email" not in data["settlements"][0]


# --- delete ---------------------------------------------------------------------


def test_delete_get_shows_confirmation(client, make_user):
    client.force_login(make_user())
    response = client.get(reverse("account_delete"))
    assert response.status_code == 200
    assert 'name="password"' in response.content.decode()


def test_delete_get_changes_nothing(client, make_user):
    user = make_user()
    client.force_login(user)
    client.get(reverse("account_delete"))
    user.refresh_from_db()
    assert user.is_active and user.email != f"deleted-{user.pk}@invalid.example"


def test_delete_wrong_password(client, make_user):
    user = make_user()
    client.force_login(user)
    response = client.post(reverse("account_delete"), {"password": "nope"})
    assert response.status_code == 200
    user.refresh_from_db()
    assert user.is_active
    assert user.check_password(PASSWORD)


def test_delete_refused_with_open_balance_then_works_after_settling(client, make_wg):
    wg, anna, (ben,) = make_wg(name="Altbau", members=1)
    _expense(wg, anna, [anna, ben])
    client.force_login(ben)
    response = client.post(reverse("account_delete"), {"password": PASSWORD})
    assert response.status_code == 200
    assert "Altbau" in response.content.decode()
    ben.refresh_from_db()
    assert ben.is_active and ben.email != f"deleted-{ben.pk}@invalid.example"
    assert Membership.objects.active().filter(user=ben).exists()

    record_settlement(wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=1500)
    response = client.post(reverse("account_delete"), {"password": PASSWORD})
    assert response.status_code == 302
    ben.refresh_from_db()
    assert not ben.is_active


def test_delete_refused_for_former_wg_with_balance(client, make_wg):
    from wgs.services import leave_wg

    wg, anna, (ben,) = make_wg(name="Altbau", members=1)
    _expense(wg, anna, [anna, ben])
    leave_wg(membership=ben.memberships.get(wg=wg))
    client.force_login(ben)
    client.post(reverse("account_delete"), {"password": PASSWORD})
    ben.refresh_from_db()
    assert ben.is_active


def test_service_refuses_open_balance(make_wg):
    from django.core.exceptions import ValidationError

    wg, anna, (ben,) = make_wg(members=1)
    _expense(wg, anna, [anna, ben])
    with pytest.raises(ValidationError):
        services.delete_account(ben)


def test_delete_success(client, make_wg):
    wg, anna, (ben, cem) = make_wg(name="Altbau", members=2)
    _expense(wg, anna, [anna, ben, cem], cents=3000)
    record_settlement(wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=1000)
    # Anna (admin) is owed 2000; she is settled by Cem, then ben-less state is checked.
    record_settlement(wg=wg, actor=cem, from_user=cem, to_user=anna, amount_cents=1000)
    assert balance_map(wg)[anna.pk] == 0
    Absence.objects.create(wg=wg, user=anna, week=week_start())
    Token.objects.create(user=anna)
    before = {k: v for k, v in balance_map(wg).items() if k != anna.pk}
    old_email = anna.email

    client.force_login(anna)
    response = client.post(reverse("account_delete"), {"password": PASSWORD}, follow=True)

    assert response.redirect_chain[-1][0] == reverse("login")
    assert "_auth_user_id" not in client.session
    anna.refresh_from_db()
    assert anna.name == "Deleted user"
    assert anna.email == f"deleted-{anna.pk}@invalid.example"
    assert not anna.is_active
    assert not anna.has_usable_password()
    assert not Membership.objects.active().filter(user=anna).exists()
    # Admin rights were handed over.
    assert Membership.objects.active().filter(wg=wg, role="admin").count() == 1
    assert not Token.objects.filter(user=anna).exists()
    assert not Absence.objects.filter(user=anna).exists()
    assert not client.login(email=old_email, password=PASSWORD)
    assert not client.login(email=anna.email, password=PASSWORD)
    after = balance_map(wg)
    assert {k: v for k, v in after.items() if k != anna.pk} == before
    assert sum(after.values()) == 0


def test_delete_success_message_shown(client, make_user):
    user = make_user()
    client.force_login(user)
    response = client.post(reverse("account_delete"), {"password": PASSWORD}, follow=True)
    assert "deleted" in response.content.decode().lower()


def test_old_email_can_sign_up_again(client, make_user):
    user = make_user(email="anna@example.com")
    client.force_login(user)
    client.post(reverse("account_delete"), {"password": PASSWORD})
    response = client.post(
        reverse("signup"),
        {
            "email": "anna@example.com",
            "name": "Anna",
            "language": "en",
            "password1": "a-long-safe-pass-42",
            "password2": "a-long-safe-pass-42",
        },
    )
    assert response.status_code == 302
    assert User.objects.filter(email="anna@example.com", is_active=True).count() == 1


def test_export_is_not_cached(client, make_user):
    client.force_login(make_user())
    cache = client.get(reverse("account_export"))["Cache-Control"]
    assert "no-store" in cache or "private" in cache


def test_delete_scrubs_name_from_history(client, make_wg):
    wg, anna, (ben,) = make_wg(name="Altbau", members=1)
    anna.name, ben.name = "Anna Muster", "Ben Beispiel"
    anna.save()
    ben.save()
    expense = _expense(wg, anna, [anna, ben], cents=3000)
    update_expense(
        expense=expense,
        actor=anna,
        payer=anna,
        description="Strom neu",
        amount_cents=4000,
        date=date(2026, 1, 6),
        split_type="equal",
        split=[anna.pk, ben.pk],
    )
    record_settlement(wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=2000)
    assert ExpenseRevision.objects.filter(expense=expense).count() == 2

    # Ben has paid his share, so he is square and can delete his account.
    client.force_login(ben)
    client.post(reverse("account_delete"), {"password": PASSWORD})
    revisions = ExpenseRevision.objects.filter(expense=expense)
    assert "Ben Beispiel" not in json.dumps([r.data for r in revisions])
    assert "Deleted user" in json.dumps([r.data for r in revisions])
    assert "Anna Muster" in json.dumps([r.data for r in revisions])

    client.force_login(anna)
    page = client.get(expense.get_absolute_url()).content.decode()
    assert "Ben Beispiel" not in page
    assert "Deleted user" in page


def test_delete_logs_out_other_sessions_and_token(make_user):
    user = make_user()
    token = Token.objects.create(user=user)
    other = Client()
    other.force_login(user)
    assert other.get(reverse("wgs:list")).status_code == 200
    api = Client()
    assert api.get("/api/wgs/", HTTP_AUTHORIZATION=f"Token {token.key}").status_code == 200

    services.delete_account(user)

    response = other.get(reverse("wgs:list"))
    assert response.status_code == 302
    assert response["Location"].startswith(reverse("login"))
    # DRF answers 403 here (session auth is listed first, so no 401 challenge).
    assert api.get("/api/wgs/", HTTP_AUTHORIZATION=f"Token {token.key}").status_code in (401, 403)
