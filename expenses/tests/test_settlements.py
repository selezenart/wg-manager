import random
from datetime import date

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse

from expenses import services
from expenses.balances import balance_map
from expenses.models import Settlement
from expenses.splits import EQUAL, SHARES
from wgs import services as wg_services

from .conftest import membership

pytestmark = pytest.mark.django_db


def add(wg, payer, amount, split, split_type=EQUAL):
    return services.create_expense(
        wg=wg, actor=payer, payer=payer, description="x", amount_cents=amount,
        date=date(2026, 11, 1), split_type=split_type, split=split,
    )


def pay_all(wg):
    for t in services.suggested_transfers(wg):
        services.record_settlement(
            wg=wg, actor=t["from_user"], from_user=t["from_user"],
            to_user=t["to_user"], amount_cents=t["cents"],
        )


# --- services -----------------------------------------------------------------


def test_suggestions_for_simple_case(flat):
    wg, anna, ben, cem = flat
    add(wg, anna, 3000, [anna.pk, ben.pk, cem.pk])
    result = {(t["from_user"].name, t["to_user"].name, t["cents"])
              for t in services.suggested_transfers(wg)}
    assert result == {("Ben", "Anna", 1000), ("Cem", "Anna", 1000)}


def test_settlement_moves_balances(flat):
    wg, anna, ben, _ = flat
    add(wg, anna, 1000, [anna.pk, ben.pk])
    services.record_settlement(wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=300)
    assert balance_map(wg)[anna.pk] == 200
    assert balance_map(wg)[ben.pk] == -200


@pytest.mark.parametrize("seed", range(8))
def test_paying_suggestions_clears_random_expense_sets(flat, make_user, seed):
    """Acceptance criterion: after paying the suggested transfers, every
    balance is exactly 0,00 €, for random expense sets."""
    wg, anna, ben, cem = flat
    people = [anna, ben, cem]
    rng = random.Random(seed)
    for _ in range(rng.randint(3, 4)):  # a few more flatmates
        u = make_user()
        invite = wg_services.create_invite(membership=membership(anna, wg))
        wg_services.accept_invite(user=u, token=invite.token)
        people.append(u)
    for _ in range(30):
        payer = rng.choice(people)
        group = rng.sample(people, rng.randint(1, len(people)))
        if rng.random() < 0.5:
            add(wg, payer, rng.randint(1, 30_000), [p.pk for p in group])
        else:
            add(wg, payer, rng.randint(1, 30_000),
                {p.pk: rng.randint(1, 4) for p in group}, SHARES)
    n = sum(1 for c in balance_map(wg).values() if c)
    assert len(services.suggested_transfers(wg)) <= max(n - 1, 0)
    pay_all(wg)
    assert all(c == 0 for c in balance_map(wg).values())
    assert services.suggested_transfers(wg) == []


def test_bystander_cannot_record_but_admin_can(flat):
    wg, anna, ben, cem = flat  # anna is admin
    add(wg, ben, 1000, [ben.pk, cem.pk])
    with pytest.raises(PermissionDenied):
        services.record_settlement(wg=wg, actor=cem, from_user=anna, to_user=ben, amount_cents=1)
    services.record_settlement(wg=wg, actor=anna, from_user=cem, to_user=ben, amount_cents=500)
    assert balance_map(wg)[cem.pk] == 0


def test_outsider_cannot_record(flat, make_user):
    wg, anna, ben, _ = flat
    outsider = make_user()
    with pytest.raises(PermissionDenied):
        services.record_settlement(
            wg=wg, actor=outsider, from_user=outsider, to_user=anna, amount_cents=100
        )


def test_payment_to_non_member_rejected(flat, make_wg):
    wg, anna, _, _ = flat
    _, stranger, _ = make_wg(name="Other")
    with pytest.raises(ValidationError):
        services.record_settlement(
            wg=wg, actor=anna, from_user=anna, to_user=stranger, amount_cents=100
        )


def test_payment_to_self_rejected(flat):
    wg, anna, _, _ = flat
    with pytest.raises(ValidationError):
        services.record_settlement(wg=wg, actor=anna, from_user=anna, to_user=anna, amount_cents=1)


def test_zero_payment_rejected(flat):
    wg, anna, ben, _ = flat
    with pytest.raises(ValidationError):
        services.record_settlement(wg=wg, actor=anna, from_user=ben, to_user=anna, amount_cents=0)


def test_former_member_with_debt_can_still_pay(flat):
    wg, anna, ben, _ = flat
    add(wg, anna, 1000, [anna.pk, ben.pk])
    wg_services.leave_wg(membership=membership(ben, wg))
    services.record_settlement(wg=wg, actor=anna, from_user=ben, to_user=anna, amount_cents=500)
    assert balance_map(wg)[ben.pk] == 0


def test_undo_restores_balance(flat):
    wg, anna, ben, _ = flat
    add(wg, anna, 1000, [anna.pk, ben.pk])
    s = services.record_settlement(
        wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=500
    )
    services.undo_settlement(settlement=s, actor=anna)
    assert balance_map(wg)[ben.pk] == -500
    services.undo_settlement(settlement=s, actor=anna)  # second undo is harmless
    s.refresh_from_db()
    assert s.deleted_by == anna


def test_bystander_cannot_undo(flat):
    wg, anna, ben, cem = flat
    add(wg, ben, 1000, [ben.pk, cem.pk])
    s = services.record_settlement(wg=wg, actor=cem, from_user=cem, to_user=ben, amount_cents=500)
    m = membership(anna, wg)
    m.role = m.Role.MEMBER
    m.save()
    with pytest.raises(PermissionDenied):
        services.undo_settlement(settlement=s, actor=anna)


# --- views --------------------------------------------------------------------


def test_settle_page_and_mark_as_paid(client, flat):
    wg, anna, ben, cem = flat
    add(wg, anna, 3000, [anna.pk, ben.pk, cem.pk])
    client.force_login(ben)
    page = client.get(reverse("expenses:settle", args=[wg.pk])).content.decode()
    assert "Mark as paid" in page
    assert "Anna or Cem can mark this" not in page  # Ben's own transfer is markable

    resp = client.post(
        reverse("expenses:settlement_create", args=[wg.pk]),
        {"from_user": ben.pk, "to_user": anna.pk, "amount": "10.00"},
    )
    assert resp.status_code == 302
    assert balance_map(wg)[ben.pk] == 0
    page = client.get(reverse("expenses:settle", args=[wg.pk])).content.decode()
    # Only Cem → Anna is left; Ben is neither side nor admin, so he can't mark it.
    assert "Cem or Anna can mark this" in page
    assert "Mark as paid" not in page


def test_settle_page_when_settled(client, flat):
    wg, anna, _, _ = flat
    client.force_login(anna)
    page = client.get(reverse("expenses:settle", args=[wg.pk])).content.decode()
    assert "Everyone is settled up" in page


def test_outsider_gets_404(client, flat, make_user):
    wg = flat[0]
    client.force_login(make_user())
    assert client.get(reverse("expenses:settle", args=[wg.pk])).status_code == 404
    resp = client.post(reverse("expenses:settlement_create", args=[wg.pk]), {})
    assert resp.status_code == 404


def test_tampered_post_with_outsider_creates_nothing(client, flat, make_wg):
    wg, anna, _, _ = flat
    _, stranger, _ = make_wg(name="Other")
    client.force_login(anna)
    resp = client.post(
        reverse("expenses:settlement_create", args=[wg.pk]),
        {"from_user": stranger.pk, "to_user": anna.pk, "amount": "5"},
        follow=True,
    )
    assert resp.status_code == 200
    assert not Settlement.objects.exists()


def test_bad_amount_shows_error(client, flat):
    wg, anna, ben, _ = flat
    client.force_login(anna)
    resp = client.post(
        reverse("expenses:settlement_create", args=[wg.pk]),
        {"from_user": ben.pk, "to_user": anna.pk, "amount": "abc"},
        follow=True,
    )
    assert "Enter an amount" in resp.content.decode()
    assert not Settlement.objects.exists()


def test_bystander_post_shows_error(client, flat):
    wg, anna, ben, cem = flat
    client.force_login(cem)
    resp = client.post(
        reverse("expenses:settlement_create", args=[wg.pk]),
        {"from_user": ben.pk, "to_user": anna.pk, "amount": "5"},
        follow=True,
    )
    assert "Only the two people involved" in resp.content.decode()
    assert not Settlement.objects.exists()


def test_undo_via_view_and_cross_wg_404(client, flat, make_wg):
    wg, anna, ben, _ = flat
    add(wg, anna, 1000, [anna.pk, ben.pk])
    s = services.record_settlement(wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=500)
    other, olga, _ = make_wg(name="Other")
    client.force_login(olga)
    assert client.post(
        reverse("expenses:settlement_undo", args=[other.pk, s.pk])
    ).status_code == 404
    client.force_login(ben)
    client.post(reverse("expenses:settlement_undo", args=[wg.pk, s.pk]))
    s.refresh_from_db()
    assert s.deleted_at is not None
    page = client.get(reverse("expenses:settle", args=[wg.pk])).content.decode()
    assert "undone by" in page


def test_bystander_undo_via_view_shows_error(client, flat):
    wg, anna, ben, cem = flat
    add(wg, ben, 1000, [ben.pk, cem.pk])
    s = services.record_settlement(wg=wg, actor=cem, from_user=cem, to_user=ben, amount_cents=500)
    m = membership(anna, wg)
    m.role = m.Role.MEMBER
    m.save()
    client.force_login(anna)
    client.post(reverse("expenses:settlement_undo", args=[wg.pk, s.pk]))
    s.refresh_from_db()
    assert s.deleted_at is None
