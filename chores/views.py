from datetime import date, timedelta

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from wgs.permissions import membership_required

from . import services
from .forms import ChoreForm
from .models import Absence, Chore, ChoreAssignment, week_start


def _week_from(request):
    raw = request.GET.get("week") or request.POST.get("week")
    if raw:
        try:
            return week_start(date.fromisoformat(raw))
        except ValueError:
            pass
    return week_start()


def _back(wg, week):
    return redirect(f"{reverse('chores:plan', args=[wg.pk])}?week={week.isoformat()}")


@membership_required()
def plan(request, wg, membership):
    week = _week_from(request)
    this_week = week_start()
    editable = this_week <= week <= this_week + timedelta(days=7)
    if editable:
        services.ensure_week(wg, week)

    assignments = (
        ChoreAssignment.objects.filter(wg=wg, week=week)
        .select_related("chore", "assignee", "swapped_from", "done_by")
        .order_by("chore__name")
    )
    away_ids = set(Absence.objects.filter(wg=wg, week=week).values_list("user_id", flat=True))
    members = [m.user for m in wg.active_memberships()]

    owed = services.debts(wg, this_week)
    done_counts = {}
    for uid in ChoreAssignment.objects.filter(
        wg=wg, status=ChoreAssignment.Status.DONE
    ).values_list("done_by_id", flat=True):
        done_counts[uid] = done_counts.get(uid, 0) + 1
    fairness = [
        {"user": u, "done": done_counts.get(u.pk, 0), "owed": round(float(owed.get(u.pk, 0)), 1)}
        for u in members
    ]

    return render(
        request,
        "chores/plan.html",
        {
            "wg": wg,
            "membership": membership,
            "week": week,
            "week_end": week + timedelta(days=6),
            "is_current": week == this_week,
            "editable": editable,
            "prev_week": week - timedelta(days=7),
            "next_week": week + timedelta(days=7),
            "show_next": week < this_week + timedelta(days=7),
            "assignments": assignments,
            "away": [u for u in members if u.pk in away_ids],
            "i_am_away": request.user.pk in away_ids,
            "fairness": fairness,
            "has_chores": Chore.objects.filter(wg=wg, active=True).exists(),
        },
    )


def _assignment_action(action, success):
    @require_POST
    @membership_required()
    def view(request, wg, membership, assignment_id):
        assignment = get_object_or_404(ChoreAssignment, pk=assignment_id, wg=wg)
        if assignment.week < week_start():
            messages.error(request, _("Past weeks can't be changed."))
            return _back(wg, assignment.week)
        try:
            action(assignment=assignment, actor=request.user)
        except (PermissionDenied, ValidationError) as exc:
            messages.error(request, "; ".join(getattr(exc, "messages", [str(exc)])))
        else:
            messages.success(request, success())
        return _back(wg, assignment.week)

    return view


assignment_done = _assignment_action(services.mark_done, lambda: _("Nice, marked as done."))
assignment_take = _assignment_action(services.take_over, lambda: _("It's yours now."))
assignment_skip = _assignment_action(
    services.skip, lambda: _("Skipped. It stays on the list for next time.")
)
assignment_reopen = _assignment_action(services.reopen, lambda: _("Back to open."))


@require_POST
@membership_required()
def away(request, wg, membership):
    week = _week_from(request)
    is_away = request.POST.get("away") == "1"
    try:
        services.set_away(wg=wg, actor=request.user, week=week, away=is_away)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(
            request,
            _("Marked as away. Your tasks went to the others.") if is_away
            else _("Welcome back."),
        )
    return _back(wg, week)


@membership_required()
def manage(request, wg, membership):
    form = ChoreForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        services.create_chore(wg=wg, actor=request.user, **form.cleaned_data)
        messages.success(request, _("Chore added. It's in the plan from this week."))
        return redirect("chores:manage", wg.pk)
    chores = Chore.objects.filter(wg=wg).order_by("-active", "name")
    return render(request, "chores/manage.html", {"wg": wg, "form": form, "chores": chores})


@require_POST
@membership_required()
def chore_toggle(request, wg, membership, chore_id):
    chore = get_object_or_404(Chore, pk=chore_id, wg=wg)
    services.set_chore_active(chore=chore, actor=request.user, active=not chore.active)
    return redirect("chores:manage", wg.pk)

