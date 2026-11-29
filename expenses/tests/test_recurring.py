from datetime import date
from unittest import mock

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from config.celery import app as celery_app
from expenses import services
from expenses.models import Expense, RecurringExpense
from expenses.splits import EQUAL, EXACT, SHARES
from expenses.tasks import create_recurring_expenses
from wgs import services as wg_services

from .conftest import membership

pytestmark = pytest.mark.django_db


def make_recurring(wg, actor, payer, day=1, amount=3999, split_type=EQUAL, split=None, **kw):
    return services.create_recurring(
        wg=wg, actor=actor, payer=payer, description=kw.get("description", "Internet"),
        amount_cents=amount, split_type=split_type, split=split, day_of_month=day,
    )


def test_create_stores_split_with_string_keys(flat):
    wg, anna, ben, cem = flat
    r = make_recurring(wg, anna, anna, split_type=SHARES, split={anna.pk: 2, ben.pk: 1})
    r.refresh_from_db()
    assert r.split == {str(anna.pk): 2, str(ben.pk): 1}
    assert r.split_for_service() == {anna.pk: 2, ben.pk: 1}


def test_create_validates_split(flat):
    wg, anna, ben, _ = flat
    with pytest.raises(ValidationError):
        make_recurring(wg, anna, anna, split_type=EXACT, split={anna.pk: 100})


def test_outsider_cannot_create(flat, make_user):
    wg, anna, _, _ = flat
    with pytest.raises(PermissionDenied):
        make_recurring(wg, make_user(), anna, split=[anna.pk])


def test_not_due_yet(flat):
    wg, anna, ben, cem = flat
    make_recurring(wg, anna, anna, day=15, split=[anna.pk, ben.pk, cem.pk])
    result = services.run_recurring_expenses(today=date(2026, 11, 14))
    assert result["not_due"] == 1
    assert not Expense.objects.exists()


def test_creates_once_per_month(flat):
    """Acceptance criterion: running the monthly job twice creates each
    recurring expense only once."""
    wg, anna, ben, cem = flat
    r = make_recurring(wg, anna, anna, day=3, split=[anna.pk, ben.pk, cem.pk])
    first = services.run_recurring_expenses(today=date(2026, 11, 3))
    second = services.run_recurring_expenses(today=date(2026, 11, 3))
    third = services.run_recurring_expenses(today=date(2026, 11, 20))
    assert first["created"] == 1
    assert second == {"created": 0, "already": 1, "not_due": 0, "failed": 0}
    assert third["already"] == 1
    e = Expense.objects.get()
    assert e.recurring_source == r and e.recurring_period == date(2026, 11, 1)
    assert e.date == date(2026, 11, 3)
    assert e.amount_cents == 3999
    assert e.revisions.get().actor == anna

    services.run_recurring_expenses(today=date(2026, 12, 5))
    assert Expense.objects.count() == 2


def test_late_run_catches_up(flat):
    wg, anna, ben, _ = flat
    make_recurring(wg, anna, anna, day=1, split=[anna.pk, ben.pk])
    services.run_recurring_expenses(today=date(2026, 11, 17))
    assert Expense.objects.get().date == date(2026, 11, 1)


def test_day_31_in_february(flat):
    wg, anna, ben, _ = flat
    make_recurring(wg, anna, anna, day=31, split=[anna.pk, ben.pk])
    assert services.run_recurring_expenses(today=date(2027, 2, 27))["not_due"] == 1
    services.run_recurring_expenses(today=date(2027, 2, 28))
    assert Expense.objects.get().date == date(2027, 2, 28)


def test_paused_cost_is_skipped(flat):
    wg, anna, ben, _ = flat
    r = make_recurring(wg, anna, anna, split=[anna.pk, ben.pk])
    services.set_recurring_active(recurring=r, actor=ben, active=False)
    services.run_recurring_expenses(today=date(2026, 11, 2))
    assert not Expense.objects.exists()


def test_deleted_instance_is_not_recreated(flat):
    wg, anna, ben, _ = flat
    make_recurring(wg, anna, anna, split=[anna.pk, ben.pk])
    services.run_recurring_expenses(today=date(2026, 11, 2))
    services.delete_expense(expense=Expense.objects.get(), actor=anna)
    services.run_recurring_expenses(today=date(2026, 11, 3))
    assert Expense.objects.count() == 1


def test_concurrent_run_is_caught_by_database(flat):
    """If two runs pass the 'already exists?' check at the same time, the
    unique constraint stops the second insert."""
    wg, anna, ben, _ = flat
    make_recurring(wg, anna, anna, split=[anna.pk, ben.pk])
    services.run_recurring_expenses(today=date(2026, 11, 2))
    real_filter = Expense.objects.filter

    def blind_filter(*args, **kwargs):
        qs = real_filter(*args, **kwargs)
        if "recurring_source" in kwargs:
            return qs.none()  # pretend we didn't see the existing one
        return qs

    with mock.patch.object(Expense.objects, "filter", side_effect=blind_filter):
        result = services.run_recurring_expenses(today=date(2026, 11, 2))
    assert result["already"] == 1
    assert Expense.objects.count() == 1


def test_payer_moved_out_is_reported(flat):
    wg, anna, ben, cem = flat
    r = make_recurring(wg, anna, ben, split=[anna.pk, ben.pk, cem.pk])
    wg_services.leave_wg(membership=membership(ben, wg))
    result = services.run_recurring_expenses(today=date(2026, 11, 2))
    assert result["failed"] == 1
    r.refresh_from_db()
    assert "payer moved out" in r.last_error
    assert not Expense.objects.exists()

    services.update_recurring(
        recurring=r, actor=anna, payer=anna, description=r.description, amount_cents=3999,
        split_type=EQUAL, split=[anna.pk, cem.pk], day_of_month=1,
    )
    r.refresh_from_db()
    assert r.last_error == ""
    assert services.run_recurring_expenses(today=date(2026, 11, 2))["created"] == 1


def test_equal_split_drops_former_members(flat):
    wg, anna, ben, cem = flat
    make_recurring(wg, anna, anna, amount=3000, split=[anna.pk, ben.pk, cem.pk])
    wg_services.leave_wg(membership=membership(cem, wg))
    services.run_recurring_expenses(today=date(2026, 11, 2))
    e = Expense.objects.get()
    assert dict(e.shares.values_list("user_id", "amount_cents")) == {anna.pk: 1500, ben.pk: 1500}


def test_exact_split_with_former_member_fails(flat):
    wg, anna, ben, cem = flat
    r = make_recurring(
        wg, anna, anna, amount=3000, split_type=EXACT, split={anna.pk: 2000, cem.pk: 1000}
    )
    wg_services.leave_wg(membership=membership(cem, wg))
    assert services.run_recurring_expenses(today=date(2026, 11, 2))["failed"] == 1
    r.refresh_from_db()
    assert "moved out" in r.last_error


def test_error_clears_after_success(flat):
    wg, anna, ben, _ = flat
    r = make_recurring(wg, anna, anna, split=[anna.pk, ben.pk])
    RecurringExpense.objects.filter(pk=r.pk).update(last_error="old problem")
    services.run_recurring_expenses(today=date(2026, 11, 2))
    r.refresh_from_db()
    assert r.last_error == ""


def test_celery_task_and_schedule(flat):
    wg, anna, ben, _ = flat
    make_recurring(wg, anna, anna, day=1, split=[anna.pk, ben.pk])
    result = create_recurring_expenses()
    assert result["created"] == 1
    entry = celery_app.conf.beat_schedule["create-recurring-expenses"]
    assert entry["task"] == "expenses.tasks.create_recurring_expenses"


# --- views --------------------------------------------------------------------


def recurring_post(members, **overrides):
    data = {
        "description": "Rundfunkbeitrag",
        "amount": "18,36",
        "day_of_month": "15",
        "payer": members[0].pk,
        "split_type": "equal",
    }
    for u in members:
        data[f"in_{u.pk}"] = "on"
        data[f"weight_{u.pk}"] = "1"
        data[f"exact_{u.pk}"] = ""
    data.update(overrides)
    return data


def test_create_and_edit_via_views(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(ben)
    resp = client.post(
        reverse("expenses:recurring_create", args=[wg.pk]), recurring_post([anna, ben, cem])
    )
    assert resp.status_code == 302
    r = RecurringExpense.objects.get()
    assert r.amount_cents == 1836 and r.day_of_month == 15 and r.created_by == ben

    resp = client.get(reverse("expenses:recurring_edit", args=[wg.pk, r.pk]))
    form = resp.context["form"]
    assert form.initial["day_of_month"] == 15
    assert form.initial["amount"] == "18.36"
    assert form[f"in_{cem.pk}"].initial is True

    client.post(
        reverse("expenses:recurring_edit", args=[wg.pk, r.pk]),
        recurring_post([anna, ben, cem], amount="20", day_of_month="31"),
    )
    r.refresh_from_db()
    assert r.amount_cents == 2000 and r.day_of_month == 31

    page = client.get(reverse("expenses:recurring", args=[wg.pk])).content.decode()
    assert "Rundfunkbeitrag" in page


def test_edit_form_prefills_shares(client, flat):
    wg, anna, ben, cem = flat
    r = make_recurring(wg, anna, anna, amount=9000, split_type=SHARES,
                       split={anna.pk: 2, ben.pk: 1})
    client.force_login(anna)
    form = client.get(reverse("expenses:recurring_edit", args=[wg.pk, r.pk])).context["form"]
    assert form[f"weight_{anna.pk}"].initial == 2
    assert form[f"weight_{cem.pk}"].initial == 0


def test_invalid_day_rejected(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(anna)
    resp = client.post(
        reverse("expenses:recurring_create", args=[wg.pk]),
        recurring_post([anna, ben, cem], day_of_month="32"),
    )
    assert "day_of_month" in resp.context["form"].errors


def test_toggle_via_view(client, flat):
    wg, anna, ben, _ = flat
    r = make_recurring(wg, anna, anna, split=[anna.pk, ben.pk])
    client.force_login(ben)
    client.post(reverse("expenses:recurring_toggle", args=[wg.pk, r.pk]))
    r.refresh_from_db()
    assert not r.active
    page = client.get(reverse("expenses:recurring", args=[wg.pk])).content.decode()
    assert "Resume" in page


def test_recurring_isolation(client, flat, make_wg):
    wg, anna, ben, _ = flat
    r = make_recurring(wg, anna, anna, split=[anna.pk, ben.pk])
    other, olga, _ = make_wg(name="Other")
    client.force_login(olga)
    assert client.get(reverse("expenses:recurring", args=[wg.pk])).status_code == 404
    assert client.get(reverse("expenses:recurring_edit", args=[other.pk, r.pk])).status_code == 404
    assert client.post(
        reverse("expenses:recurring_toggle", args=[other.pk, r.pk])
    ).status_code == 404
    r.refresh_from_db()
    assert r.active
