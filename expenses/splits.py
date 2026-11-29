"""Pure functions that split an amount in cents between people.

Rule for leftover cents (e.g. 10,00 € split 3 ways = 3,34 + 3,33 + 3,33):
they go one by one to the people with the largest fractional remainder; ties
go to the payer first, then by lowest user id. So the result is always
deterministic and the shares always sum to the total.
"""

from django.utils.translation import gettext as _

from .money import format_euro


class SplitError(ValueError):
    pass


EQUAL = "equal"
SHARES = "shares"
EXACT = "exact"


def _tie_order(user_ids, payer_id):
    return sorted(user_ids, key=lambda uid: (uid != payer_id, uid))


def split_by_weights(total, weights, payer_id):
    """Split `total` cents in proportion to integer `weights` {user_id: weight}."""
    if total <= 0:
        raise SplitError(_("The total must be more than 0."))
    weights = {uid: int(w) for uid, w in weights.items()}
    if any(w < 0 for w in weights.values()):
        raise SplitError(_("Shares cannot be negative."))
    weights = {uid: w for uid, w in weights.items() if w > 0}
    weight_sum = sum(weights.values())
    if weight_sum == 0:
        raise SplitError(_("Choose at least one person to share this."))

    result, remainders = {}, {}
    for uid, w in weights.items():
        result[uid], remainders[uid] = divmod(total * w, weight_sum)

    leftover = total - sum(result.values())
    order = {uid: i for i, uid in enumerate(_tie_order(weights, payer_id))}
    for uid in sorted(weights, key=lambda u: (-remainders[u], order[u]))[:leftover]:
        result[uid] += 1
    return result


def split_equal(total, participant_ids, payer_id):
    return split_by_weights(total, {uid: 1 for uid in participant_ids}, payer_id)


def split_exact(total, amounts):
    """Use the given amounts {user_id: cents}; they must add up to `total`."""
    if total <= 0:
        raise SplitError(_("The total must be more than 0."))
    amounts = {uid: int(c) for uid, c in amounts.items() if int(c) != 0}
    if any(c < 0 for c in amounts.values()):
        raise SplitError(_("Amounts cannot be negative."))
    if not amounts:
        raise SplitError(_("Choose at least one person to share this."))
    entered = sum(amounts.values())
    if entered != total:
        params = {
            "entered": format_euro(entered),
            "total": format_euro(total),
            "diff": format_euro(abs(total - entered)),
        }
        if entered < total:
            msg = _("The amounts add up to %(entered)s, but the total is %(total)s. "
                    "%(diff)s is still missing.")
        else:
            msg = _("The amounts add up to %(entered)s, but the total is %(total)s. "
                    "That is %(diff)s too much.")
        raise SplitError(msg % params)
    return amounts


def compute_shares(split_type, total, payer_id, split):
    """Dispatch on split type.

    `split` is a list of user ids for EQUAL, {user_id: weight} for SHARES and
    {user_id: cents} for EXACT.
    """
    if split_type == EQUAL:
        return split_equal(total, split, payer_id)
    if split_type == SHARES:
        return split_by_weights(total, split, payer_id)
    if split_type == EXACT:
        return split_exact(total, split)
    raise SplitError(f"Unknown split type: {split_type}")
