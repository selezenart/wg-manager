from datetime import timedelta

import pytest

from chores.models import ChoreAssignment, week_start
from shopping.models import ShoppingItem

pytestmark = pytest.mark.django_db


# --- Putzplan ------------------------------------------------------------------


def test_plan_this_week(flat, client_for, make_assignment):
    wg, admin, ben, cem = flat
    a = make_assignment(wg, admin)
    response = client_for(ben).get(f"/api/wgs/{wg.pk}/putzplan/")
    assert response.status_code == 200
    assert response.data["week"] == week_start().isoformat()
    (row,) = response.data["assignments"]
    assert row["id"] == a.pk
    assert row["chore_name"] == "Bad"
    assert set(row) == {
        "id",
        "chore",
        "chore_name",
        "assignee",
        "status",
        "swapped_from",
        "done_by",
    }


def test_plan_next_week_is_planned_but_past_and_far_future_are_not(
    flat, client_for, make_assignment
):
    wg, admin, ben, cem = flat
    make_assignment(wg, admin)
    client = client_for(ben)
    nxt = week_start() + timedelta(days=7)
    assert len(client.get(f"/api/wgs/{wg.pk}/putzplan/?week={nxt}").data["assignments"]) == 1
    far = week_start() + timedelta(days=28)
    assert client.get(f"/api/wgs/{wg.pk}/putzplan/?week={far}").data["assignments"] == []
    assert not ChoreAssignment.objects.filter(week=far).exists()
    past = week_start() - timedelta(days=14)
    assert client.get(f"/api/wgs/{wg.pk}/putzplan/?week={past}").data["assignments"] == []


def test_plan_bad_week_falls_back_to_this_week(flat, client_for):
    wg, admin, ben, cem = flat
    response = client_for(ben).get(f"/api/wgs/{wg.pk}/putzplan/?week=nonsense")
    assert response.data["week"] == week_start().isoformat()


def test_done_then_reopen(flat, client_for, make_assignment):
    wg, admin, ben, cem = flat
    a = make_assignment(wg, admin)
    client = client_for(ben)
    response = client.post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/done/")
    assert response.status_code == 200, response.content
    assert response.data["status"] == "done"
    assert response.data["done_by"] == ben.pk
    response = client.post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/reopen/")
    assert response.status_code == 200
    assert response.data["status"] == "open"


def test_take_over(flat, client_for, make_assignment):
    wg, admin, ben, cem = flat
    a = make_assignment(wg, admin)
    mine = client_for(ben if a.assignee_id != ben.pk else cem)
    me = ben if a.assignee_id != ben.pk else cem
    response = mine.post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/take/")
    assert response.status_code == 200
    assert response.data["assignee"] == me.pk
    assert response.data["swapped_from"] == a.assignee_id


def test_take_non_open_is_400(flat, client_for, make_assignment):
    wg, admin, ben, cem = flat
    a = make_assignment(wg, admin)
    client = client_for(admin)
    client.post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/done/")
    response = client.post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/take/")
    assert response.status_code == 400
    assert response.data["detail"]


def test_skip_by_assignee_and_bystander_forbidden(flat, client_for, make_assignment):
    wg, admin, ben, cem = flat
    a = make_assignment(wg, admin)
    users = {u.pk: u for u in (admin, ben, cem)}
    bystander = next(
        u
        for pk, u in users.items()
        if pk != a.assignee_id and not u.memberships.get(wg=wg).is_admin
    )
    response = client_for(bystander).post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/skip/")
    assert response.status_code == 403
    a.refresh_from_db()
    assert a.status == "open"
    response = client_for(users[a.assignee_id]).post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/skip/")
    assert response.status_code == 200
    assert response.data["status"] == "skipped"


@pytest.mark.parametrize("action", ["done", "take", "skip", "reopen"])
def test_past_week_is_400(flat, client_for, make_assignment, action):
    wg, admin, ben, cem = flat
    a = make_assignment(wg, admin)
    ChoreAssignment.objects.filter(pk=a.pk).update(week=week_start() - timedelta(days=7))
    response = client_for(admin).post(f"/api/wgs/{wg.pk}/tasks/{a.pk}/{action}/")
    assert response.status_code == 400
    a.refresh_from_db()
    assert a.status == "open"


# --- Shopping ------------------------------------------------------------------


def test_add_toggle_delete(flat, client_for):
    wg, admin, ben, cem = flat
    client = client_for(ben)
    created = client.post(
        f"/api/wgs/{wg.pk}/shopping/", {"name": "Milk", "quantity": "2 l"}, format="json"
    )
    assert created.status_code == 201, created.content
    item_id = created.data["id"]
    assert created.data["quantity"] == "2 l"
    assert created.data["added_by"] == ben.pk
    assert created.data["is_bought"] is False
    toggled = client.post(f"/api/wgs/{wg.pk}/shopping/{item_id}/toggle/")
    assert toggled.status_code == 200
    assert toggled.data["is_bought"] is True
    assert client.post(f"/api/wgs/{wg.pk}/shopping/{item_id}/toggle/").data["is_bought"] is False
    assert client.get(f"/api/wgs/{wg.pk}/shopping/").data["count"] == 1
    assert client.delete(f"/api/wgs/{wg.pk}/shopping/{item_id}/").status_code == 204
    assert ShoppingItem.objects.count() == 0


def test_add_blank_name_is_400(flat, client_for):
    wg = flat[0]
    client = client_for(flat[2])
    assert (
        client.post(f"/api/wgs/{wg.pk}/shopping/", {"name": "   "}, format="json").status_code
        == 400
    )
    assert client.post(f"/api/wgs/{wg.pk}/shopping/", {}, format="json").status_code == 400


def test_checkout_creates_expense(flat, client_for, make_item):
    wg, admin, ben, cem = flat
    items = [make_item(wg, admin, "Milk"), make_item(wg, admin, "Bread")]
    client = client_for(ben)
    for item in items:
        client.post(f"/api/wgs/{wg.pk}/shopping/{item.pk}/toggle/")
    response = client.post(
        f"/api/wgs/{wg.pk}/shopping/checkout/",
        {"item_ids": [i.pk for i in items], "amount_cents": 900},
        format="json",
    )
    assert response.status_code == 201, response.content
    assert response.data["amount_cents"] == 900
    assert response.data["payer"] == ben.pk
    assert [s["amount_cents"] for s in response.data["shares"]] == [300, 300, 300]
    assert set(ShoppingItem.objects.values_list("expense_id", flat=True)) == {response.data["id"]}
    # billed items can't be toggled or deleted any more
    assert client.post(f"/api/wgs/{wg.pk}/shopping/{items[0].pk}/toggle/").status_code == 400
    assert client.delete(f"/api/wgs/{wg.pk}/shopping/{items[0].pk}/").status_code == 400


def test_checkout_unbought_items_is_400(flat, client_for, make_item):
    wg, admin, ben, cem = flat
    item = make_item(wg, admin)
    response = client_for(ben).post(
        f"/api/wgs/{wg.pk}/shopping/checkout/",
        {"item_ids": [item.pk], "amount_cents": 100},
        format="json",
    )
    assert response.status_code == 400


def test_checkout_needs_items_and_amount(flat, client_for):
    wg = flat[0]
    client = client_for(flat[2])
    assert (
        client.post(
            f"/api/wgs/{wg.pk}/shopping/checkout/",
            {"item_ids": [], "amount_cents": 5},
            format="json",
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/wgs/{wg.pk}/shopping/checkout/", {"item_ids": [1]}, format="json"
        ).status_code
        == 400
    )
