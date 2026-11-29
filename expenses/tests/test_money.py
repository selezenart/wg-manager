import pytest
from django.utils import translation

from expenses.money import cents_to_input, format_euro, parse_euro


@pytest.mark.parametrize(
    "text,cents",
    [
        ("12,50", 1250),
        ("12.50", 1250),
        ("12.5", 1250),
        ("12", 1200),
        ("0,01", 1),
        (" 7 € ", 700),
        ("1.234,56", 123456),
        ("1,234.56", 123456),
        ("1 234,56", 123456),
    ],
)
def test_parse_euro(text, cents):
    assert parse_euro(text) == cents


@pytest.mark.parametrize("text", ["", "abc", "-5", "0", "0,00", "1,234", "12,345", "1e3", "12,"])
def test_parse_euro_rejects(text):
    # "1,234" is ambiguous (German 1,234 € or English 1234 €), so it is rejected.
    with pytest.raises(ValueError):
        parse_euro(text)


def test_format_euro_german():
    with translation.override("de"):
        assert format_euro(123456) == "1.234,56 €"
        assert format_euro(-50) == "−0,50 €"


def test_format_euro_english():
    with translation.override("en"):
        assert format_euro(123456) == "1,234.56 €"
        assert format_euro(0) == "0.00 €"


def test_cents_to_input_roundtrips():
    for cents in (1, 99, 100, 1250, 123456):
        assert parse_euro(cents_to_input(cents)) == cents
