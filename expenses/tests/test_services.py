import random
from datetime import date

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from expenses import services
from expenses.balances import balance_map, wg_balances
from expenses.models import Expense, ExpenseRevision
from expenses.splits import EQUAL, EXACT, SHARES
from wgs import services as wg_services

from .conftest import membership

pytestmark = pytest.mark.django_db


def add(wg, actor, payer, amount, split_type=EQUAL, split=None, **kw):
    return services.create_expense(
        wg=wg,
        actor=actor,
        payer=payer,
        description=kw.pop("description", "Groceries"),
        amount_cents=amount,
        date=kw.pop("date", date(2026, 11, 1)),
        split_type=split_type,
        split=split,
        **kw,
    )


def shares_of(expense):
    return dict(expense.shares.values_list("user__name", "amount_cents"))


def test_equal_split_rounding_goes_to_payer(flat):
    wg, anna, ben, cem = flat
    e = add(wg, anna, ben, 1000, split=[anna.pk, ben.pk, cem.pk])
    assert shares_of(e) == {"Anna": 333, "Ben": 334, "Cem": 333}


def test_shares_split_stores_weights(flat):
    wg, anna, ben, _cem = flat
    e = add(wg, anna, anna, 9000, SHARES, {anna.pk: 2, ben.pk: 1})
    assert shares_of(e) == {"Anna": 6000, "Ben": 3000}
    assert dict(e.shares.values_list("user__name", "weight")) == {"Anna": 2, "Ben": 1}


def test_exact_split_must_match_total(flat):
    wg, anna, ben, _ = flat
    with pytest.raises(ValidationError):
        add(wg, anna, anna, 1000, EXACT, {anna.pk: 500, ben.pk: 400})
    assert not Expense.objects.exists()


def test_create_writes_revision(flat):
    wg, anna, ben, _ = flat
    e = add(wg, anna, anna, 500, split=[anna.pk, ben.pk])
    rev = e.revisions.get()
    assert rev.action == ExpenseRevision.Action.CREATED
    assert rev.actor == anna
    assert rev.data["amount_cents"] == 500
    assert {s["name"] for s in rev.data["shares"]} == {"Anna", "Ben"}


def test_outsider_cannot_create(flat, make_user):
    wg, anna, _, _ = flat
    with pytest.raises(PermissionDenied):
        add(wg, make_user(), anna, 500, split=[anna.pk])


def test_share_with_non_member_rejected(flat, make_wg):
    wg, anna, _, _ = flat
    _, stranger, _ = make_wg(name="Other")
    with pytest.raises(ValidationError):
        add(wg, anna, anna, 500, split=[anna.pk, stranger.pk])
    with pytest.raises(ValidationError):
        add(wg, anna, stranger, 500, split=[anna.pk])


def test_update_changes_shares_and_records_history(flat):
    wg, anna, ben, cem = flat
    e = add(wg, anna, anna, 900, split=[anna.pk, ben.pk, cem.pk])
    services.update_expense(
        expense=e, actor=ben, payer=ben, description="Drogerie", amount_cents=600,
        date=date(2026, 11, 2), split_type=EQUAL, split=[ben.pk, cem.pk],
    )
    e.refresh_from_db()
    assert e.payer == ben and e.amount_cents == 600
    assert shares_of(e) == {"Ben": 300, "Cem": 300}
    assert list(e.revisions.values_list("action", flat=True)) == ["updated", "created"]


def test_former_member_can_stay_on_edited_expense(flat):
    wg, anna, ben, cem = flat
    e = add(wg, anna, ben, 900, split=[anna.pk, ben.pk, cem.pk])
    wg_services.leave_wg(membership=membership(ben, wg))
    services.update_expense(
        expense=e, actor=anna, payer=ben, description="Fixed typo", amount_cents=900,
        date=e.date, split_type=EQUAL, split=[anna.pk, ben.pk, cem.pk],
    )
    # ...but a former member can't be added to a new expense.
    with pytest.raises(ValidationError):
        add(wg, anna, anna, 100, split=[anna.pk, ben.pk])


def test_delete_is_soft_and_leaves_balances(flat):
    wg, anna, ben, _ = flat
    e = add(wg, anna, anna, 1000, split=[anna.pk, ben.pk])
    assert balance_map(wg)[anna.pk] == 500
    services.delete_expense(expense=e, actor=ben)
    e.refresh_from_db()
    assert e.is_deleted and e.deleted_by == ben
    assert all(v == 0 for v in balance_map(wg).values())
    assert e.revisions.first().action == "deleted"
    # Deleting twice is harmless and doesn't add history.
    services.delete_expense(expense=e, actor=ben)
    assert e.revisions.count() == 2


def test_cannot_edit_deleted(flat):
    wg, anna, _, _ = flat
    e = add(wg, anna, anna, 1000, split=[anna.pk])
    services.delete_expense(expense=e, actor=anna)
    with pytest.raises(ValidationError):
        services.update_expense(
            expense=e, actor=anna, payer=anna, description="x", amount_cents=1,
            date=e.date, split_type=EQUAL, split=[anna.pk],
        )


def test_outsider_cannot_delete(flat, make_user):
    wg, anna, _, _ = flat
    e = add(wg, anna, anna, 1000, split=[anna.pk])
    with pytest.raises(PermissionDenied):
        services.delete_expense(expense=e, actor=make_user())


def test_receipt_extension_validated(flat, receipt_file):
    wg, anna, _, _ = flat
    with pytest.raises(ValidationError):
        add(wg, anna, anna, 100, split=[anna.pk], receipt=receipt_file(name="evil.html"))


def test_balances_example(flat):
    wg, anna, ben, cem = flat
    add(wg, anna, anna, 3000, split=[anna.pk, ben.pk, cem.pk])  # Anna paid 30 € for all
    add(wg, anna, ben, 1000, split=[anna.pk, ben.pk])  # Ben paid 10 € for Anna and himself
    balances = {b.user.name: b.cents for b in wg_balances(wg)}
    assert balances == {"Anna": 1500, "Ben": -500, "Cem": -1000}


def test_balances_include_former_members_who_owe(flat):
    wg, anna, ben, _ = flat
    add(wg, anna, anna, 1000, split=[anna.pk, ben.pk])
    wg_services.leave_wg(membership=membership(ben, wg))
    rows = {b.user.name: b for b in wg_balances(wg)}
    assert rows["Ben"].cents == -500 and not rows["Ben"].is_member


def test_balances_are_isolated_per_wg(flat, make_wg):
    wg, anna, ben, _ = flat
    other, olga, _ = make_wg(name="Other")
    add(wg, anna, anna, 1000, split=[anna.pk, ben.pk])
    add(other, olga, olga, 777, split=[olga.pk])
    assert set(balance_map(wg)) == {anna.pk, ben.pk}


@pytest.mark.parametrize("seed", range(5))
def test_random_expense_sets_always_balance_to_zero(flat, seed):
    """Acceptance criterion: no cent is ever lost. Random amounts, payers and
    split types; the sum of all balances must stay exactly 0."""
    wg, anna, ben, cem = flat
    rng = random.Random(seed)
    people = [anna, ben, cem]
    expected = {p.pk: 0 for p in people}
    for _ in range(40):
        payer = rng.choice(people)
        amount = rng.randint(1, 50_000)
        kind = rng.choice([EQUAL, SHARES, EXACT])
        group = rng.sample(people, rng.randint(1, 3))
        if kind == EQUAL:
            split = [p.pk for p in group]
        elif kind == SHARES:
            split = {p.pk: rng.randint(1, 5) for p in group}
        else:
            if amount <= len(group):
                group = group[:1]
            cut = sorted(rng.sample(range(1, amount), len(group) - 1))
            bounds = [0, *cut, amount]
            split = {p.pk: bounds[i + 1] - bounds[i] for i, p in enumerate(group)}
        e = add(wg, anna, payer, amount, kind, split)
        expected[payer.pk] += amount
        for uid, cents in e.shares.values_list("user_id", "amount_cents"):
            expected[uid] -= cents
    result = balance_map(wg)
    assert sum(result.values()) == 0
    assert {k: v for k, v in result.items()} == expected
