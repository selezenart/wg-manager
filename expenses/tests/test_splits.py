import pytest
from hypothesis import given
from hypothesis import strategies as st

from expenses.splits import (
    EQUAL,
    EXACT,
    SHARES,
    SplitError,
    compute_shares,
    split_by_weights,
    split_equal,
    split_exact,
)


def test_equal_split_leftover_goes_to_payer_first():
    # 10,00 € between 3: one cent left over, the payer (id 2) gets it.
    assert split_equal(1000, [1, 2, 3], payer_id=2) == {1: 333, 2: 334, 3: 333}


def test_equal_split_leftover_then_lowest_id():
    # Payer not sharing: leftovers go to lowest ids.
    assert split_equal(1001, [5, 3, 4], payer_id=9) == {3: 334, 4: 334, 5: 333}


def test_equal_split_single_person():
    assert split_equal(999, [7], payer_id=1) == {7: 999}


def test_weights_proportional():
    # Rent-like split 2:1 of 90,00 €.
    assert split_by_weights(9000, {1: 2, 2: 1}, payer_id=1) == {1: 6000, 2: 3000}


def test_weights_largest_remainder_wins():
    # 100 cents at 1:1:1:1:1:1:1 → 14 each + 2 leftovers to payer and lowest id.
    result = split_by_weights(100, dict.fromkeys(range(1, 8), 1), payer_id=4)
    assert sum(result.values()) == 100
    assert result[4] == 15 and result[1] == 15
    assert all(v == 14 for k, v in result.items() if k not in (1, 4))


def test_zero_weight_excludes_person():
    assert split_by_weights(500, {1: 1, 2: 0}, payer_id=1) == {1: 500}


@pytest.mark.parametrize(
    "call",
    [
        lambda: split_equal(1000, [], payer_id=1),
        lambda: split_by_weights(1000, {1: 0, 2: 0}, payer_id=1),
        lambda: split_by_weights(1000, {1: -1, 2: 3}, payer_id=1),
        lambda: split_by_weights(0, {1: 1}, payer_id=1),
        lambda: split_exact(1000, {1: 600, 2: 300}),
        lambda: split_exact(1000, {1: 1100, 2: -100}),
        lambda: split_exact(1000, {}),
        lambda: split_exact(0, {1: 0}),
        lambda: compute_shares("thirds", 1000, 1, [1]),
    ],
)
def test_invalid_splits_raise(call):
    with pytest.raises(SplitError):
        call()


def test_exact_split_drops_zero_rows():
    assert split_exact(1000, {1: 1000, 2: 0}) == {1: 1000}


def test_compute_shares_dispatches():
    assert compute_shares(EQUAL, 300, 1, [1, 2, 3]) == {1: 100, 2: 100, 3: 100}
    assert compute_shares(SHARES, 300, 1, {1: 2, 2: 1}) == {1: 200, 2: 100}
    assert compute_shares(EXACT, 300, 1, {1: 250, 2: 50}) == {1: 250, 2: 50}


# --- property-based tests: no cent is ever lost or invented -------------------

totals = st.integers(min_value=1, max_value=10_000_000)  # up to 100.000 €
people = st.lists(st.integers(min_value=1, max_value=50), min_size=1, max_size=10, unique=True)


@given(total=totals, ids=people, data=st.data())
def test_property_equal_split(total, ids, data):
    payer = data.draw(st.sampled_from(ids + [999]))
    result = split_equal(total, ids, payer)
    assert sum(result.values()) == total
    assert set(result) == set(ids)
    assert max(result.values()) - min(result.values()) <= 1


@given(
    total=totals,
    weights=st.dictionaries(
        st.integers(min_value=1, max_value=50),
        st.integers(min_value=0, max_value=20),
        min_size=1,
        max_size=10,
    ).filter(lambda w: sum(w.values()) > 0),
    payer=st.integers(min_value=1, max_value=50),
)
def test_property_weighted_split(total, weights, payer):
    result = split_by_weights(total, weights, payer)
    weight_sum = sum(weights.values())
    assert sum(result.values()) == total
    for uid, cents in result.items():
        exact = total * weights[uid] / weight_sum
        assert abs(cents - exact) < 1  # never more than one cent from the fair share
    assert all(weights[uid] > 0 for uid in result)


@given(amounts=st.dictionaries(st.integers(1, 50), st.integers(1, 100_000), min_size=1))
def test_property_exact_split_accepts_matching_total(amounts):
    assert split_exact(sum(amounts.values()), amounts) == amounts
