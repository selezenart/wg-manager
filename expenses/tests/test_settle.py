import random

import pytest
from hypothesis import given
from hypothesis import strategies as st

from expenses.settle import Transfer, settle


def apply(balances, transfers):
    after = dict(balances)
    for t in transfers:
        after[t.from_id] += t.cents
        after[t.to_id] -= t.cents
    return after


def test_nothing_to_settle():
    assert settle({}) == []
    assert settle({1: 0, 2: 0}) == []


def test_two_people():
    assert settle({1: 500, 2: -500}) == [Transfer(2, 1, 500)]


def test_one_creditor_many_debtors():
    result = settle({1: 2000, 2: -1000, 3: -1000})
    assert sorted(result) == [Transfer(2, 1, 1000), Transfer(3, 1, 1000)]


def test_exact_match_saves_a_transfer():
    # Greedy alone: 4 → 1 (70), 3 → 1 (30), 3 → 2 (20), 5 → 2 (30) = 4 transfers.
    # Pairing the equal amounts first (3 → 2, 50) leaves 4 and 5 paying 1: 3 transfers.
    balances = {1: 100, 2: 50, 3: -50, 4: -70, 5: -30}
    result = settle(balances)
    assert Transfer(3, 2, 50) in result
    assert len(result) == 3
    assert all(v == 0 for v in apply(balances, result).values())


def test_demo_wg():
    # The seed_demo WG: Anna +45,13, Ben +5,07, Cem −50,20.
    assert sorted(settle({1: 4513, 2: 507, 3: -5020})) == [
        Transfer(3, 1, 4513),
        Transfer(3, 2, 507),
    ]


def test_rejects_unbalanced_input():
    with pytest.raises(ValueError):
        settle({1: 100, 2: -99})


def test_order_of_input_does_not_matter():
    balances = {7: 1234, 3: -400, 9: -834, 1: 300, 4: -300}
    items = list(balances.items())
    expected = settle(balances)
    for seed in range(10):
        random.Random(seed).shuffle(items)
        assert settle(dict(items)) == expected


balance_sets = (
    st.dictionaries(
        st.integers(min_value=1, max_value=30),
        st.integers(min_value=-500_000, max_value=500_000),
        min_size=1,
        max_size=12,
    )
    .map(lambda d: {**d, 999: -sum(d.values())})  # make it sum to zero
)


@given(balance_sets)
def test_property_settles_everything_in_at_most_n_minus_1(balances):
    transfers = settle(balances)
    nonzero = sum(1 for c in balances.values() if c != 0)

    assert all(v == 0 for v in apply(balances, transfers).values())
    assert len(transfers) <= max(nonzero - 1, 0)
    assert all(t.cents > 0 for t in transfers)
    assert all(t.from_id != t.to_id for t in transfers)
    payers = {t.from_id for t in transfers}
    receivers = {t.to_id for t in transfers}
    assert not payers & receivers  # nobody both pays and receives
    assert all(balances[u] < 0 for u in payers)
    assert all(balances[u] > 0 for u in receivers)
