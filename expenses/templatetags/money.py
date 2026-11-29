from django import template

from expenses.money import format_euro

register = template.Library()


@register.filter
def euro(cents):
    """{{ expense.amount_cents|euro }} → '12,50 €' (German) or '12.50 €' (English)."""
    if cents in (None, ""):
        return ""
    return format_euro(int(cents))


@register.filter
def euro_abs(cents):
    """Like `euro` without the sign, for sentences such as 'You owe 5,00 €'."""
    if cents in (None, ""):
        return ""
    return format_euro(abs(int(cents)))
