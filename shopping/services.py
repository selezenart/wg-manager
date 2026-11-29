from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from expenses import services as expense_services
from expenses.splits import EQUAL
from wgs.services import get_active_membership

from .models import ShoppingItem


def _check(wg, actor):
    if get_active_membership(actor, wg) is None:
        raise PermissionDenied(_("Only WG members can change the shopping list."))


def add_item(*, wg, actor, name, quantity=""):
    _check(wg, actor)
    name = name.strip()
    if not name:
        raise ValidationError(_("What should we buy?"))
    return ShoppingItem.objects.create(
        wg=wg, name=name, quantity=quantity.strip(), added_by=actor
    )


@transaction.atomic
def set_bought(*, item, actor, bought):
    item = ShoppingItem.objects.select_for_update().get(pk=item.pk)
    _check(item.wg, actor)
    if item.is_billed:
        raise ValidationError(_("This item is already part of an expense."))
    if bought and not item.is_bought:
        item.bought_by, item.bought_at = actor, timezone.now()
    elif not bought:
        item.bought_by, item.bought_at = None, None
    item.save(update_fields=["bought_by", "bought_at"])
    return item


def delete_item(*, item, actor):
    _check(item.wg, actor)
    if item.is_billed:
        raise ValidationError(_("This item is already part of an expense."))
    item.delete()


def trip_description(items):
    names = ", ".join(i.name for i in items)
    text = _("Shopping: %(items)s") % {"items": names}
    return text if len(text) <= 200 else text[:199] + "…"


@transaction.atomic
def checkout(*, wg, actor, item_ids, amount_cents, date=None):
    """Turn bought items into one expense, paid by `actor` and split equally
    between all current members. One step from the shopping trip to the
    balances."""
    _check(wg, actor)
    items = list(
        ShoppingItem.objects.select_for_update()
        .filter(wg=wg, pk__in=item_ids, bought_at__isnull=False, expense__isnull=True)
        .order_by("added_at")
    )
    if not items or len(items) != len(set(item_ids)):
        raise ValidationError(_("Choose bought items that aren't billed yet."))
    members = list(wg.memberships.active().values_list("user_id", flat=True))
    expense = expense_services.create_expense(
        wg=wg,
        actor=actor,
        payer=actor,
        description=trip_description(items),
        amount_cents=amount_cents,
        date=date or timezone.localdate(),
        split_type=EQUAL,
        split=members,
    )
    ShoppingItem.objects.filter(pk__in=[i.pk for i in items]).update(expense=expense)
    return expense
