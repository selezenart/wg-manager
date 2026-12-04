"""Auth, WG listing, schema, and the 404 rule for every endpoint with an object id."""

import pytest
from rest_framework.test import APIClient

from chores.models import ChoreAssignment
from expenses import services as expense_services
from expenses.models import Expense, Settlement
from shopping.models import ShoppingItem

pytestmark = pytest.mark.django_db


def test_token_auth_works(make_user):
    user = make_user(email="a@example.com", password="pw-123456")
    client = APIClient()
    response = client.post(
        "/api/auth/token/", {"username": "a@example.com", "password": "pw-123456"}
    )
    assert response.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Token {response.data['token']}")
    assert client.get("/api/wgs/").status_code == 200
    assert user.pk


@pytest.mark.parametrize("path", ["/api/wgs/", "/api/wgs/1/", "/api/wgs/1/expenses/"])
def test_anonymous_is_rejected(path):
    assert APIClient().get(path).status_code in (401, 403)


def test_wg_list_and_detail(flat, other, client_for):
    wg, admin, ben, cem = flat
    other_wg = other[0]
    client = client_for(ben)
    listing = client.get("/api/wgs/").data
    assert [w["id"] for w in listing["results"]] == [wg.pk]
    detail = client.get(f"/api/wgs/{wg.pk}/").data
    assert detail["my_role"] == "member"
    assert {m["id"] for m in detail["members"]} == {admin.pk, ben.pk, cem.pk}
    assert set(detail["members"][0]) == {"id", "name", "role", "joined_at"}
    assert client.get(f"/api/wgs/{other_wg.pk}/").status_code == 404


def test_former_member_loses_access(flat, client_for):
    from wgs import services as wg_services

    wg, admin, ben, cem = flat
    wg_services.leave_wg(membership=ben.memberships.get(wg=wg))
    client = client_for(ben)
    assert client.get("/api/wgs/").data["results"] == []
    assert client.get(f"/api/wgs/{wg.pk}/expenses/").status_code == 404


def test_schema_and_docs(client_for, make_user):
    client = client_for(make_user())
    assert client.get("/api/schema/").status_code == 200
    assert client.get("/api/docs/").status_code == 200


@pytest.mark.parametrize(
    "suffix", ["expenses/", "balances/", "settle-up/", "settlements/", "putzplan/", "shopping/"]
)
def test_outsider_gets_404_on_every_wg_list(flat, other, client_for, suffix):
    wg = flat[0]
    outsider = other[1]
    assert client_for(outsider).get(f"/api/wgs/{wg.pk}/{suffix}").status_code == 404
    assert client_for(outsider).get(f"/api/wgs/999999/{suffix}").status_code == 404


def _objects(flat, other, make_expense, make_assignment, make_item):
    """One object per kind in WG B ('other'), plus WG A's own ids."""
    wg_b, admin_b, member_b = other
    expense = make_expense(wg_b, admin_b)
    settlement = expense_services.record_settlement(
        wg=wg_b, actor=member_b, from_user=member_b, to_user=admin_b, amount_cents=100
    )
    assignment = make_assignment(wg_b, admin_b)
    item = make_item(wg_b, admin_b)
    return {
        "expense": expense.pk,
        "settlement": settlement.pk,
        "assignment": assignment.pk,
        "item": item.pk,
    }


CASES = [
    ("get", "expenses/{expense}/", None),
    (
        "put",
        "expenses/{expense}/",
        {
            "description": "x",
            "amount_cents": 100,
            "payer": "ME",
            "split_type": "equal",
            "split": ["ME"],
        },
    ),
    ("patch", "expenses/{expense}/", {"description": "x"}),
    ("delete", "expenses/{expense}/", None),
    ("delete", "settlements/{settlement}/", None),
    ("post", "tasks/{assignment}/done/", None),
    ("post", "tasks/{assignment}/take/", None),
    ("post", "tasks/{assignment}/skip/", None),
    ("post", "tasks/{assignment}/reopen/", None),
    ("delete", "shopping/{item}/", None),
    ("post", "shopping/{item}/toggle/", None),
]


def _fill(value, user, ids):
    if isinstance(value, dict):
        return {k: _fill(v, user, ids) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, user, ids) for v in value]
    if value == "ME":
        return user.pk
    if isinstance(value, str) and value.startswith("{"):
        return ids[value.strip("{}")]
    return value


def _counts():
    return (
        Expense.objects.live().count(),
        Settlement.objects.live().count(),
        ShoppingItem.objects.count(),
        tuple(ChoreAssignment.objects.values_list("pk", "status", "assignee_id")),
        tuple(ShoppingItem.objects.values_list("pk", "bought_at", "expense_id")),
    )


@pytest.mark.parametrize("method,path,body", CASES)
def test_other_wgs_objects_are_404(
    flat, other, client_for, make_expense, make_assignment, make_item, method, path, body
):
    wg_a, admin_a, ben, cem = flat
    wg_b, admin_b, member_b = other
    ids = _objects(flat, other, make_expense, make_assignment, make_item)
    before = _counts()
    url_path = path.format(**ids)

    # A member of WG A, object from WG B under WG A's URL.
    member_client = client_for(ben)
    payload = _fill(body, ben, ids)
    response = getattr(member_client, method)(
        f"/api/wgs/{wg_a.pk}/{url_path}", payload, format="json"
    )
    assert response.status_code == 404, response.content

    # An outsider using WG B's own URL.
    outsider_client = client_for(ben)
    payload = _fill(body, ben, ids)
    response = getattr(outsider_client, method)(
        f"/api/wgs/{wg_b.pk}/{url_path}", payload, format="json"
    )
    assert response.status_code == 404, response.content

    assert _counts() == before


def test_checkout_ignores_other_wgs_items(
    flat, other, client_for, make_expense, make_assignment, make_item
):
    from shopping import services as shopping_services

    wg_a, admin_a, ben, cem = flat
    wg_b, admin_b, member_b = other
    ids = _objects(flat, other, make_expense, make_assignment, make_item)
    item = ShoppingItem.objects.get(pk=ids["item"])
    shopping_services.set_bought(item=item, actor=admin_b, bought=True)
    before = _counts()
    body = {"item_ids": [item.pk], "amount_cents": 500}
    # Wrong WG in the URL: the item is not found there, so nothing is billed.
    url_a = f"/api/wgs/{wg_a.pk}/shopping/checkout/"
    assert client_for(ben).post(url_a, body, format="json").status_code == 400
    # An outsider on WG B's URL gets 404.
    url_b = f"/api/wgs/{wg_b.pk}/shopping/checkout/"
    assert client_for(ben).post(url_b, body, format="json").status_code == 404
    assert _counts() == before
