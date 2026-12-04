"""Money helpers. All amounts are integer euro cents; floats never touch money."""

import re
from decimal import Decimal, InvalidOperation

from django.utils.formats import number_format
from django.utils.translation import gettext as _

_ALLOWED = re.compile(r"^\d+([.,]\d{1,2})?$")


def parse_euro(text):
    """Turn user input like '12,50', '12.5', '1.234,56' or '7 €' into cents.

    Raises ValueError for empty, negative, zero or over-precise amounts.
    """
    s = str(text).strip().replace("€", "").replace(" ", "").replace(" ", "")
    if "," in s and "." in s:
        # The last separator is the decimal one; the other is a thousands separator.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "")
        else:
            s = s.replace(",", "")
    if not _ALLOWED.match(s):
        raise ValueError(_("Enter an amount like 12,50"))
    try:
        value = Decimal(s.replace(",", "."))
    except InvalidOperation as exc:  # pragma: no cover - regex already guards this
        raise ValueError(_("Enter an amount like 12,50")) from exc
    cents = int(value * 100)
    if cents <= 0:
        raise ValueError(_("The amount must be more than 0"))
    return cents


def format_euro(cents):
    """Format cents for display in the active language, e.g. '12,50 €' in German."""
    sign = "−" if cents < 0 else ""
    value = Decimal(abs(int(cents))) / 100
    return f"{sign}{number_format(value, 2, force_grouping=True)} €"


def cents_to_input(cents):
    """Format cents for an input field: '12.50' (always a dot, no grouping)."""
    return f"{Decimal(int(cents)) / 100:.2f}"
