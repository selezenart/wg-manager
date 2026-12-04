import pytest

from expenses.models import Expense, ExpenseRevision

pytestmark = pytest.mark.django_db


def _body(wg_users, **extra):
    admin, ben, cem = wg_users
    body = {
        "description": "Strom",
        "amount_cents": 9000,
        "date": "2026-03-01",
        "payer": admin.pk,
        "split_type": "equal",
        "split": [admin.pk, ben.pk, cem.pk],
    }
    body.update(extra)
    return body


@pytest.fixture
def users(flat):
    _, admin, ben, cem = flat
    return admin, ben, cem


def test_create_equal(flat, users, client_for):
    wg = flat[0]
    response = client_for(users[0]).post(f"/api/wgs/{wg.pk}/expenses/", _body(users), format="json")
    assert response.status_code == 201, response.content
    data = response.data
    assert data["amount_cents"] == 9000
    assert data["split"] == sorted(u.pk for u in users) or set(data["split"]) == {
        u.pk for u in users
    }
    assert sorted(s["amount_cents"] for s in data["shares"]) == [3000, 3000, 3000]
    assert data["created_by"] == users[0].pk
    assert ExpenseRevision.objects.filter(expense_id=data["id"], action="created").exists()


def test_create_shares(flat, users, client_for):
    wg = flat[0]
    admin, ben, cem = users
    body = _body(users, split_type="shares", split={str(admin.pk): 2, str(ben.pk): 1})
    response = client_for(admin).post(f"/api/wgs/{wg.pk}/expenses/", body, format="json")
    assert response.status_code == 201, response.content
    amounts = {s["user"]: s["amount_cents"] for s in response.data["shares"]}
    assert amounts == {admin.pk: 6000, ben.pk: 3000}
    assert response.data["split"] == {str(admin.pk): 2, str(ben.pk): 1}


def test_create_exact(flat, users, client_for):
    wg = flat[0]
    admin, ben, cem = users
    body = _body(users, split_type="exact", split={str(ben.pk): 4000, str(cem.pk): 5000})
    response = client_for(admin).post(f"/api/wgs/{wg.pk}/expenses/", body, format="json")
    assert response.status_code == 201, response.content
    assert response.data["split"] == {str(ben.pk): 4000, str(cem.pk): 5000}


def test_exact_split_that_does_not_add_up_is_400(flat, users, client_for):
    wg = flat[0]
    admin, ben, cem = users
    body = _body(users, split_type="exact", split={str(ben.pk): 1000, str(cem.pk): 1000})
    response = client_for(admin).post(f"/api/wgs/{wg.pk}/expenses/", body, format="json")
    assert response.status_code == 400
    assert response.data["detail"]
    assert Expense.objects.count() == 0


@pytest.mark.parametrize(
    "extra",
    [
        {"split": {"1": 5}},  # equal needs a list
        {"split_type": "shares", "split": [1, 2]},  # shares need an object
        {"split_type": "shares", "split": {"abc": 1}},
        {"split_type": "shares", "split": {"1": 1.5}},
        {"split": [True]},
        {"amount_cents": 0},
        {"split_type": "bogus"},
    ],
)
def test_bad_shape_is_400(flat, users, client_for, extra):
    wg = flat[0]
    response = client_for(users[0]).post(
        f"/api/wgs/{wg.pk}/expenses/", _body(users, **extra), format="json"
    )
    assert response.status_code == 400
    assert Expense.objects.count() == 0


def test_missing_split_is_400(flat, users, client_for):
    wg = flat[0]
    body = _body(users)
    del body["split"]
    assert (
        client_for(users[0]).post(f"/api/wgs/{wg.pk}/expenses/", body, format="json").status_code
        == 400
    )


def test_payer_from_another_wg_is_400(flat, other, users, client_for):
    wg = flat[0]
    stranger = other[1]
    body = _body(users, payer=stranger.pk)
    response = client_for(users[0]).post(f"/api/wgs/{wg.pk}/expenses/", body, format="json")
    assert response.status_code == 400
    assert Expense.objects.count() == 0


def test_create_without_date_uses_today(flat, users, client_for):
    wg = flat[0]
    body = _body(users)
    del body["date"]
    response = client_for(users[0]).post(f"/api/wgs/{wg.pk}/expenses/", body, format="json")
    assert response.status_code == 201
    assert response.data["date"]


def test_list_and_retrieve_hide_deleted(flat, users, client_for, make_expense):
    wg, admin = flat[0], users[0]
    keep = make_expense(wg, admin)
    gone = make_expense(wg, admin, cents=500)
    client = client_for(users[1])
    assert client.delete(f"/api/wgs/{wg.pk}/expenses/{gone.pk}/").status_code == 204
    listing = client.get(f"/api/wgs/{wg.pk}/expenses/").data
    assert [e["id"] for e in listing["results"]] == [keep.pk]
    assert client.get(f"/api/wgs/{wg.pk}/expenses/{gone.pk}/").status_code == 404
    assert client.get(f"/api/wgs/{wg.pk}/expenses/{keep.pk}/").status_code == 200
    gone.refresh_from_db()
    assert gone.deleted_at and gone.revisions.filter(action="deleted").exists()


def test_put_updates_and_writes_history(flat, users, client_for, make_expense):
    wg, admin = flat[0], users[0]
    expense = make_expense(wg, admin)
    body = _body(users, description="Neu", amount_cents=6000)
    response = client_for(users[1]).put(
        f"/api/wgs/{wg.pk}/expenses/{expense.pk}/", body, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.data["description"] == "Neu"
    assert [s["amount_cents"] for s in response.data["shares"]] == [2000, 2000, 2000]
    assert expense.revisions.filter(action="updated").exists()


def test_patch_keeps_split_when_not_sent(flat, users, client_for, make_expense):
    wg, admin, ben, _cem = flat[0], *users
    expense = make_expense(wg, admin, members=[admin, ben])
    response = client_for(ben).patch(
        f"/api/wgs/{wg.pk}/expenses/{expense.pk}/", {"amount_cents": 1000}, format="json"
    )
    assert response.status_code == 200, response.content
    assert {s["user"]: s["amount_cents"] for s in response.data["shares"]} == {
        admin.pk: 500,
        ben.pk: 500,
    }


def test_patch_with_new_shares_split(flat, users, client_for, make_expense):
    wg, admin, ben, _cem = flat[0], *users
    expense = make_expense(wg, admin)
    body = {"split_type": "shares", "split": {str(admin.pk): 1, str(ben.pk): 2}}
    response = client_for(ben).patch(
        f"/api/wgs/{wg.pk}/expenses/{expense.pk}/", body, format="json"
    )
    assert response.status_code == 200, response.content
    assert response.data["split"] == {str(admin.pk): 1, str(ben.pk): 2}


def test_patch_keeps_shares_split(flat, users, client_for, make_expense):
    wg, admin, ben, _cem = flat[0], *users
    expense = make_expense(wg, admin)
    client = client_for(ben)
    url = f"/api/wgs/{wg.pk}/expenses/{expense.pk}/"
    client.patch(
        url,
        {"split_type": "exact", "split": {str(admin.pk): 1000, str(ben.pk): 2000}},
        format="json",
    )
    response = client.patch(url, {"description": "Renamed"}, format="json")
    assert response.status_code == 200, response.content
    assert response.data["split"] == {str(admin.pk): 1000, str(ben.pk): 2000}


def test_patch_invalid_split_is_400(flat, users, client_for, make_expense):
    wg, admin, ben, _cem = flat[0], *users
    expense = make_expense(wg, admin)
    response = client_for(ben).patch(
        f"/api/wgs/{wg.pk}/expenses/{expense.pk}/",
        {"split_type": "exact", "split": {str(ben.pk): 1}},
        format="json",
    )
    assert response.status_code == 400
    expense.refresh_from_db()
    assert expense.split_type == "equal"
