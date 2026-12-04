import pytest

from expenses.models import Settlement

pytestmark = pytest.mark.django_db


def test_balances_sum_to_zero(flat, client_for, make_expense):
    wg, admin, ben, cem = flat
    make_expense(wg, admin, cents=9000)
    make_expense(wg, ben, cents=3000)
    response = client_for(cem).get(f"/api/wgs/{wg.pk}/balances/")
    assert response.status_code == 200
    rows = response.data
    assert set(rows[0]) == {"user", "name", "cents", "is_member"}
    assert sum(r["cents"] for r in rows) == 0
    assert {r["user"] for r in rows} == {admin.pk, ben.pk, cem.pk}


def test_settle_up_then_recording_each_suggestion_zeroes_balances(flat, client_for, make_expense):
    wg, admin, ben, cem = flat
    make_expense(wg, admin, cents=9000)
    make_expense(wg, ben, cents=1000)
    client = client_for(admin)
    suggestions = client.get(f"/api/wgs/{wg.pk}/settle-up/").data
    assert suggestions
    assert set(suggestions[0]) == {"from_user", "to_user", "cents"}
    for s in suggestions:
        response = client.post(
            f"/api/wgs/{wg.pk}/settlements/",
            {"from_user": s["from_user"], "to_user": s["to_user"], "amount_cents": s["cents"]},
            format="json",
        )
        assert response.status_code == 201, response.content
    assert all(r["cents"] == 0 for r in client.get(f"/api/wgs/{wg.pk}/balances/").data)
    assert client.get(f"/api/wgs/{wg.pk}/settle-up/").data == []
    assert client.get(f"/api/wgs/{wg.pk}/settlements/").data["count"] == len(suggestions)


def test_undo_settlement(flat, client_for, make_expense):
    wg, admin, ben, cem = flat
    make_expense(wg, admin, cents=9000)
    client = client_for(ben)
    created = client.post(
        f"/api/wgs/{wg.pk}/settlements/",
        {"from_user": ben.pk, "to_user": admin.pk, "amount_cents": 3000},
        format="json",
    ).data
    assert client.delete(f"/api/wgs/{wg.pk}/settlements/{created['id']}/").status_code == 204
    assert Settlement.objects.live().count() == 0
    assert client.get(f"/api/wgs/{wg.pk}/settlements/").data["count"] == 0
    assert client.delete(f"/api/wgs/{wg.pk}/settlements/{created['id']}/").status_code == 404


def test_bystander_cannot_record_or_undo(flat, client_for, make_expense):
    wg, admin, ben, cem = flat
    body = {"from_user": ben.pk, "to_user": admin.pk, "amount_cents": 100}
    response = client_for(cem).post(f"/api/wgs/{wg.pk}/settlements/", body, format="json")
    assert response.status_code == 403
    created = client_for(ben).post(f"/api/wgs/{wg.pk}/settlements/", body, format="json").data
    assert (
        client_for(cem).delete(f"/api/wgs/{wg.pk}/settlements/{created['id']}/").status_code == 403
    )
    assert Settlement.objects.live().count() == 1


@pytest.mark.parametrize("amount", [0, -5])
def test_bad_amount_is_400(flat, client_for, amount):
    wg, admin, ben, cem = flat
    body = {"from_user": ben.pk, "to_user": admin.pk, "amount_cents": amount}
    response = client_for(ben).post(f"/api/wgs/{wg.pk}/settlements/", body, format="json")
    assert response.status_code == 400
    assert response.data["detail"]


def test_same_person_is_400(flat, client_for):
    wg, admin, ben, cem = flat
    body = {"from_user": ben.pk, "to_user": ben.pk, "amount_cents": 100}
    assert (
        client_for(ben).post(f"/api/wgs/{wg.pk}/settlements/", body, format="json").status_code
        == 400
    )
