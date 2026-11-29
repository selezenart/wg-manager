from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from expenses.money import format_euro
from wgs.permissions import membership_required

from . import services
from .forms import CheckoutForm, ItemForm
from .models import ShoppingItem


def _error_text(exc):
    return "; ".join(getattr(exc, "messages", [str(exc)]))


@membership_required()
def shopping_list(request, wg, membership):
    items = ShoppingItem.objects.filter(wg=wg).select_related("added_by", "bought_by")
    return render(
        request,
        "shopping/list.html",
        {
            "wg": wg,
            "open_items": items.filter(bought_at__isnull=True),
            "bought_items": items.filter(bought_at__isnull=False, expense__isnull=True),
            "billed_items": items.filter(expense__isnull=False)
            .select_related("expense")
            .order_by("-bought_at")[:15],
            "item_form": ItemForm(),
            "checkout_form": CheckoutForm(),
        },
    )


@require_POST
@membership_required()
def item_add(request, wg, membership):
    form = ItemForm(request.POST)
    if form.is_valid():
        services.add_item(wg=wg, actor=request.user, **form.cleaned_data)
    else:
        messages.error(request, _("Write what to buy."))
    return redirect("shopping:list", wg.pk)


@require_POST
@membership_required()
def item_toggle(request, wg, membership, item_id):
    item = get_object_or_404(ShoppingItem, pk=item_id, wg=wg)
    try:
        services.set_bought(item=item, actor=request.user, bought=not item.is_bought)
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
    return redirect("shopping:list", wg.pk)


@require_POST
@membership_required()
def item_delete(request, wg, membership, item_id):
    item = get_object_or_404(ShoppingItem, pk=item_id, wg=wg)
    try:
        services.delete_item(item=item, actor=request.user)
    except ValidationError as exc:
        messages.error(request, _error_text(exc))
    return redirect("shopping:list", wg.pk)


@require_POST
@membership_required()
def checkout(request, wg, membership):
    form = CheckoutForm(request.POST)
    item_ids = [int(i) for i in request.POST.getlist("items") if i.isdigit()]
    if not form.is_valid():
        messages.error(request, _error_text(ValidationError(form.errors["amount"])))
        return redirect("shopping:list", wg.pk)
    try:
        expense = services.checkout(
            wg=wg, actor=request.user, item_ids=item_ids, amount_cents=form.cleaned_data["amount"]
        )
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, _error_text(exc))
        return redirect("shopping:list", wg.pk)
    messages.success(
        request,
        _("Added as an expense: %(a)s, split between everyone.")
        % {"a": format_euro(expense.amount_cents)},
    )
    return redirect(expense)
