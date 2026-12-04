"""User-id fields only accept WG members, and say so with one identical message."""

import pytest

from expenses.models import Settlement
from wgs import services as wg_services

pytestmark = pytest.mark.django_db


@pytest.fixture
def users(flat):
    _, admin, ben, cem = flat
    return admin, ben, cem


def _body(users, **extra):
    admin, ben, cem = users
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


# --- PATCH that changes split_type ----------------------------------------------


@pytest.mark.parametrize("first", [None, "exact"])
def test_patch_changing_split_type_needs_a_split(flat, users, client_for, make_expense, first):
    wg, (admin, ben, _cem) = flat[0], users
    expense = make_expense(wg, admin)
    client = client_for(ben)
    url = f"/api/wgs/{wg.pk}/expenses/{expense.pk}/"
    if first:
        split = {str(admin.pk): 1500, str(ben.pk): 1500}
        sent = {"split_type": "exact", "split": split}
        assert client.patch(url, sent, format="json").status_code == 200
        change = {"split_type": "equal"}
        with_split = {"split_type": "equal", "split": [admin.pk, ben.pk]}
    else:
        change = {"split_type": "shares"}
        with_split = {"split_type": "shares", "split": {str(admin.pk): 1, str(ben.pk): 1}}
    before = client.get(url).data
    response = client.patch(url, change, format="json")
    assert response.status_code == 400
    assert "split" in response.data
    assert client.get(url).data == before
    assert client.patch(url, with_split, format="json").status_code == 200


# --- expense payer --------------------------------------------------------------


def test_unknown_foreign_and_malformed_payer_give_the_same_answer(flat, other, users, client_for):
    wg = flat[0]
    stranger = other[1]
    client = client_for(users[0])
    answers = [
        client.post(f"/api/wgs/{wg.pk}/expenses/", _body(users, payer=p), format="json")
        for p in (999999, stranger.pk, "abc")
    ]
    assert {a.status_code for a in answers} == {400}
    assert len({a.content for a in answers}) == 1
    assert "Choose a member of this WG." in answers[0].content.decode()


def test_update_may_keep_a_former_member_as_payer(flat, users, client_for, make_expense):
    wg, (admin, _ben, cem) = flat[0], users
    expense = make_expense(wg, cem)
    wg_services.leave_wg(membership=cem.memberships.get(wg=wg))
    body = _body(users, payer=cem.pk, description="Edited")
    url = f"/api/wgs/{wg.pk}/expenses/{expense.pk}/"
    response = client_for(admin).put(url, body, format="json")
    assert response.status_code == 200, response.content


def test_former_member_cannot_become_a_new_payer(flat, users, client_for, make_expense):
    wg, (admin, ben, cem) = flat[0], users
    expense = make_expense(wg, admin, members=[admin, ben])
    wg_services.leave_wg(membership=cem.memberships.get(wg=wg))
    url = f"/api/wgs/{wg.pk}/expenses/{expense.pk}/"
    response = client_for(admin).patch(url, {"payer": cem.pk}, format="json")
    assert response.status_code == 400


# --- settlement people ----------------------------------------------------------


def test_unknown_and_foreign_users_give_the_same_settlement_answer(flat, other, client_for):
    wg, admin, ben, _cem = flat
    stranger = other[1]
    client = client_for(ben)
    url = f"/api/wgs/{wg.pk}/settlements/"
    answers = {}
    for side in ("from_user", "to_user"):
        for label, bad in (("unknown", 999999), ("foreign", stranger.pk)):
            body = {"from_user": ben.pk, "to_user": admin.pk, "amount_cents": 100}
            body[side] = bad
            answers[side, label] = client.post(url, body, format="json")
    assert {a.status_code for a in answers.values()} == {400}
    for side in ("from_user", "to_user"):
        assert answers[side, "unknown"].content == answers[side, "foreign"].content
        assert "Choose a member of this WG." in answers[side, "unknown"].content.decode()
    assert Settlement.objects.count() == 0


def test_former_member_with_balance_can_still_be_paid(flat, client_for, make_expense):
    wg, admin, ben, cem = flat
    make_expense(wg, cem, cents=9000)
    wg_services.leave_wg(membership=cem.memberships.get(wg=wg))
    body = {"from_user": ben.pk, "to_user": cem.pk, "amount_cents": 3000}
    response = client_for(ben).post(f"/api/wgs/{wg.pk}/settlements/", body, format="json")
    assert response.status_code == 201, response.content


def test_former_member_without_balance_is_rejected(flat, client_for):
    wg, admin, ben, cem = flat
    wg_services.leave_wg(membership=cem.memberships.get(wg=wg))
    body = {"from_user": ben.pk, "to_user": cem.pk, "amount_cents": 100}
    response = client_for(ben).post(f"/api/wgs/{wg.pk}/settlements/", body, format="json")
    assert response.status_code == 400
