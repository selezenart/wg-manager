"""Turn balances into a short list of bank transfers that clears every debt.

Finding the truly minimal number of transfers is NP-hard (it contains the
subset-sum problem: a group whose debts cancel out among themselves can be
settled separately, saving a transfer). For a WG of a handful of people we
use a greedy method instead, which is fast and guarantees at most n − 1
transfers for n people with a non-zero balance:

1. Exact matches first: if someone owes exactly what someone else is owed,
   pair them. One transfer closes two balances.
2. Then repeatedly let the person who owes the most pay the person who is
   owed the most, as much as possible. Each transfer closes at least one
   balance, so there are at most n − 1 of them.

Ties are broken by lowest user id, so the same balances always give the same
suggestion, whatever order they arrive in.
"""

import heapq
from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Transfer:
    from_id: int
    to_id: int
    cents: int


def settle(balances):
    """`balances` maps user_id → cents (positive: is owed money, negative: owes).

    Returns a list of Transfers; paying them all makes every balance 0.
    """
    if sum(balances.values()) != 0:
        raise ValueError("Balances must sum to zero.")

    owes = {uid: -c for uid, c in balances.items() if c < 0}
    owed = {uid: c for uid, c in balances.items() if c > 0}
    transfers = []

    # 1. Exact matches, smallest ids first for determinism.
    by_amount = {}
    for uid in sorted(owed):
        by_amount.setdefault(owed[uid], []).append(uid)
    for debtor in sorted(owes):
        matches = by_amount.get(owes[debtor])
        if matches:
            creditor = matches.pop(0)
            transfers.append(Transfer(debtor, creditor, owes[debtor]))
            del owed[creditor]
            owes[debtor] = 0
    owes = {uid: c for uid, c in owes.items() if c}

    # 2. Largest debtor pays largest creditor.
    debtors = [(-c, uid) for uid, c in owes.items()]
    creditors = [(-c, uid) for uid, c in owed.items()]
    heapq.heapify(debtors)
    heapq.heapify(creditors)
    while debtors and creditors:
        d_neg, debtor = heapq.heappop(debtors)
        c_neg, creditor = heapq.heappop(creditors)
        amount = min(-d_neg, -c_neg)
        transfers.append(Transfer(debtor, creditor, amount))
        if -d_neg > amount:
            heapq.heappush(debtors, (d_neg + amount, debtor))
        if -c_neg > amount:
            heapq.heappush(creditors, (c_neg + amount, creditor))
    return transfers
