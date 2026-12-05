import os

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from wgs.permissions import membership_required

from . import services
from .balances import wg_balances
from .forms import ExpenseForm, RecurringExpenseForm, SettlementForm
from .models import RECEIPT_MAX_BYTES, Expense, RecurringExpense, Settlement
from .money import cents_to_input, format_euro

RECEIPT_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".pdf": "application/pdf",
}


def _members_for(wg, expense=None):
    """Active members, plus former members already in the expense being edited."""
    ids = set(wg.memberships.active().values_list("user_id", flat=True))
    if expense is not None:
        ids |= {expense.payer_id, *expense.shares.values_list("user_id", flat=True)}
    return get_user_model().objects.filter(pk__in=ids).order_by("name")


def _get_expense(wg, expense_id, include_deleted=False):
    qs = Expense.objects.select_related("payer", "deleted_by").filter(wg=wg)
    if not include_deleted:
        qs = qs.live()
    return get_object_or_404(qs, pk=expense_id)


def _service_kwargs(form):
    d = form.cleaned_data
    return {
        "payer": d["payer"],
        "description": d["description"],
        "amount_cents": d["amount"],
        "date": d["date"],
        "split_type": d["split_type"],
        "split": d["split"],
        "receipt": d.get("receipt") or None,
    }


@membership_required()
def expense_list(request, wg, membership):
    expenses = (
        Expense.objects.live()
        .filter(wg=wg)
        .select_related("payer")
        .prefetch_related("shares")[:100]
    )
    balances = wg_balances(wg)
    mine = next((b.cents for b in balances if b.user.pk == request.user.pk), 0)
    return render(
        request,
        "expenses/list.html",
        {"wg": wg, "membership": membership, "expenses": expenses, "balances": balances,
         "my_balance": mine},
    )


@membership_required()
def expense_create(request, wg, membership):
    members = _members_for(wg)
    form = ExpenseForm(
        request.POST or None, request.FILES or None, members=members, actor=request.user
    )
    if request.method == "POST" and form.is_valid():
        try:
            expense = services.create_expense(wg=wg, actor=request.user, **_service_kwargs(form))
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(
                request,
                _("Added “%(d)s” (%(a)s).")
                % {"d": expense.description, "a": format_euro(expense.amount_cents)},
            )
            if "add_another" in request.POST:
                return redirect("expenses:create", wg.pk)
            return redirect("expenses:list", wg.pk)
    return render(
        request,
        "expenses/form.html",
        {"wg": wg, "form": form, "expense": None, "receipt_max_bytes": RECEIPT_MAX_BYTES},
    )


@membership_required()
def expense_detail(request, wg, membership, expense_id):
    expense = _get_expense(wg, expense_id, include_deleted=True)
    revisions = list(expense.revisions.select_related("actor"))
    history = []
    for i, rev in enumerate(revisions):
        older = revisions[i + 1].data if i + 1 < len(revisions) else None
        history.append({"revision": rev, "changes": _changes(older, rev.data)})
    return render(
        request,
        "expenses/detail.html",
        {
            "wg": wg,
            "expense": expense,
            "shares": expense.shares.select_related("user"),
            "history": history,
        },
    )


@membership_required()
def expense_edit(request, wg, membership, expense_id):
    expense = _get_expense(wg, expense_id)
    members = _members_for(wg, expense)
    form = ExpenseForm(
        request.POST or None,
        request.FILES or None,
        members=members,
        actor=request.user,
        expense=expense,
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_expense(
                expense=expense,
                actor=request.user,
                clear_receipt=form.cleaned_data.get("clear_receipt", False),
                **_service_kwargs(form),
            )
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, _("Expense updated."))
            return redirect(expense)
    return render(
        request,
        "expenses/form.html",
        {"wg": wg, "form": form, "expense": expense, "receipt_max_bytes": RECEIPT_MAX_BYTES},
    )


@require_POST
@membership_required()
def expense_delete(request, wg, membership, expense_id):
    expense = _get_expense(wg, expense_id)
    services.delete_expense(expense=expense, actor=request.user)
    messages.success(request, _("Deleted “%(d)s”.") % {"d": expense.description})
    return redirect("expenses:list", wg.pk)


@membership_required()
def receipt(request, wg, membership, expense_id):
    """Receipts are private: they are only served through this permission check,
    never from a public media URL."""
    expense = _get_expense(wg, expense_id, include_deleted=True)
    if not expense.receipt:
        raise Http404
    ext = os.path.splitext(expense.receipt.name)[1].lower()
    content_type = RECEIPT_CONTENT_TYPES.get(ext)
    if content_type is None:
        raise Http404
    try:
        handle = expense.receipt.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    response = FileResponse(handle, content_type=content_type)
    response["Cache-Control"] = "private, max-age=3600"
    response["Content-Disposition"] = f'inline; filename="receipt-{expense.pk}{ext}"'
    return response


def _changes(old, new):
    """Human-readable differences between two revision snapshots."""
    if old is None:
        return []
    out = []
    if old["description"] != new["description"]:
        out.append((_("Description"), old["description"], new["description"]))
    if old["amount_cents"] != new["amount_cents"]:
        out.append(
            (_("Amount"), format_euro(old["amount_cents"]), format_euro(new["amount_cents"]))
        )
    if old["date"] != new["date"]:
        out.append((_("Date"), old["date"], new["date"]))
    if old["payer_id"] != new["payer_id"]:
        out.append((_("Paid by"), old["payer_name"], new["payer_name"]))

    def split_text(snap):
        return ", ".join(f"{s['name']} {format_euro(s['amount_cents'])}" for s in snap["shares"])

    if old["shares"] != new["shares"] or old["split_type"] != new["split_type"]:
        out.append((_("Split"), split_text(old), split_text(new)))
    if old.get("receipt") != new.get("receipt"):
        out.append((_("Receipt"), _("yes") if old.get("receipt") else _("no"),
                    _("yes") if new.get("receipt") else _("no")))
    return out


# --- settle up -----------------------------------------------------------------


def _settlement_people(wg):
    """Active members plus former members who still have a balance."""
    ids = set(wg.memberships.active().values_list("user_id", flat=True))
    ids |= {b.user.pk for b in wg_balances(wg) if b.cents}
    return get_user_model().objects.filter(pk__in=ids).order_by("name")


def _can_record(membership, from_id, to_id):
    return membership.is_admin or membership.user_id in (from_id, to_id)


@membership_required()
def settle_up(request, wg, membership):
    suggestions = services.suggested_transfers(wg)
    for s in suggestions:
        s["amount_input"] = cents_to_input(s["cents"])
        s["can_record"] = _can_record(membership, s["from_user"].pk, s["to_user"].pk)
    settlements = (
        Settlement.objects.filter(wg=wg)
        .select_related("from_user", "to_user", "created_by", "deleted_by")[:30]
    )
    for s in settlements:
        s.can_undo = s.deleted_at is None and _can_record(membership, s.from_user_id, s.to_user_id)
    form = SettlementForm(
        people=_settlement_people(wg), initial={"from_user": request.user.pk}
    )
    return render(
        request,
        "expenses/settle.html",
        {
            "wg": wg,
            "membership": membership,
            "balances": wg_balances(wg),
            "suggestions": suggestions,
            "settlements": settlements,
            "form": form,
        },
    )


@require_POST
@membership_required()
def settlement_create(request, wg, membership):
    form = SettlementForm(request.POST, people=_settlement_people(wg))
    if not form.is_valid():
        errors = [e for errs in form.errors.values() for e in errs]
        messages.error(request, " ".join(errors))
        return redirect("expenses:settle", wg.pk)
    d = form.cleaned_data
    try:
        services.record_settlement(
            wg=wg,
            actor=request.user,
            from_user=d["from_user"],
            to_user=d["to_user"],
            amount_cents=d["amount"],
        )
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, "; ".join(getattr(exc, "messages", [str(exc)])))
    else:
        messages.success(
            request,
            _("Recorded: %(f)s paid %(t)s %(a)s.")
            % {"f": d["from_user"].name, "t": d["to_user"].name, "a": format_euro(d["amount"])},
        )
    return redirect("expenses:settle", wg.pk)


@require_POST
@membership_required()
def settlement_undo(request, wg, membership, settlement_id):
    settlement = get_object_or_404(Settlement.objects.live(), pk=settlement_id, wg=wg)
    try:
        services.undo_settlement(settlement=settlement, actor=request.user)
    except PermissionDenied as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, _("Payment undone."))
    return redirect("expenses:settle", wg.pk)


# --- recurring costs -----------------------------------------------------------


def _recurring_kwargs(form):
    d = form.cleaned_data
    return {
        "payer": d["payer"],
        "description": d["description"],
        "amount_cents": d["amount"],
        "split_type": d["split_type"],
        "split": d["split"],
        "day_of_month": d["day_of_month"],
    }


@membership_required()
def recurring_list(request, wg, membership):
    items = RecurringExpense.objects.filter(wg=wg).select_related("payer")
    return render(request, "expenses/recurring_list.html", {"wg": wg, "items": items})


@membership_required()
def recurring_create(request, wg, membership):
    form = RecurringExpenseForm(
        request.POST or None, members=_members_for(wg), actor=request.user
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.create_recurring(wg=wg, actor=request.user, **_recurring_kwargs(form))
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, _("Monthly cost saved."))
            return redirect("expenses:recurring", wg.pk)
    return render(
        request, "expenses/recurring_form.html", {"wg": wg, "form": form, "item": None}
    )


@membership_required()
def recurring_edit(request, wg, membership, recurring_id):
    item = get_object_or_404(RecurringExpense, pk=recurring_id, wg=wg)
    form = RecurringExpenseForm(
        request.POST or None, members=_members_for(wg), actor=request.user, expense=item
    )
    if request.method == "POST" and form.is_valid():
        try:
            services.update_recurring(recurring=item, actor=request.user, **_recurring_kwargs(form))
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, _("Monthly cost updated."))
            return redirect("expenses:recurring", wg.pk)
    return render(
        request, "expenses/recurring_form.html", {"wg": wg, "form": form, "item": item}
    )


@require_POST
@membership_required()
def recurring_toggle(request, wg, membership, recurring_id):
    item = get_object_or_404(RecurringExpense, pk=recurring_id, wg=wg)
    services.set_recurring_active(recurring=item, actor=request.user, active=not item.active)
    return redirect("expenses:recurring", wg.pk)
