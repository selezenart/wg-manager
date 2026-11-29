from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from . import services
from .forms import WGForm
from .models import WG, Invite, Membership
from .permissions import membership_required


@login_required
def wg_list(request):
    wgs = WG.objects.filter(
        memberships__user=request.user, memberships__left_at__isnull=True
    ).order_by("name")
    if request.method == "POST":
        form = WGForm(request.POST)
        if form.is_valid():
            wg = services.create_wg(user=request.user, name=form.cleaned_data["name"])
            messages.success(request, _("WG created. Invite your flatmates next."))
            return redirect(wg)
    else:
        form = WGForm()
    return render(request, "wgs/wg_list.html", {"wgs": wgs, "form": form})


@membership_required()
def wg_detail(request, wg, membership):
    invite = None
    if membership.is_admin:
        invite = Invite.objects.filter(wg=wg, expires_at__gt=timezone.now()).first()
    return render(
        request,
        "wgs/wg_detail.html",
        {
            "wg": wg,
            "membership": membership,
            "members": wg.active_memberships(),
            "invite": invite,
            "invite_url": request.build_absolute_uri(invite.get_absolute_url())
            if invite
            else None,
        },
    )


@require_POST
@membership_required(admin=True)
def invite_create(request, wg, membership):
    services.create_invite(membership=membership)
    messages.success(request, _("New invite link created. Older links no longer work."))
    return redirect(wg)


@login_required
def join(request, token):
    invite = Invite.objects.select_related("wg").filter(token=token).first()
    if invite is None or not invite.is_valid:
        return render(request, "wgs/join_invalid.html", status=404)
    if services.get_active_membership(request.user, invite.wg):
        return redirect(invite.wg)
    if request.method == "POST":
        try:
            membership, _created = services.accept_invite(user=request.user, token=token)
        except ValidationError:
            return render(request, "wgs/join_invalid.html", status=404)
        messages.success(request, _("Welcome to %(wg)s!") % {"wg": membership.wg})
        return redirect(membership.wg)
    return render(request, "wgs/join.html", {"invite": invite})


@require_POST
@membership_required()
def leave(request, wg, membership):
    services.leave_wg(membership=membership)
    messages.success(request, _("You left %(wg)s.") % {"wg": wg})
    return redirect("wgs:list")


@require_POST
@membership_required(admin=True)
def remove_member(request, wg, membership, membership_id):
    target = get_object_or_404(
        Membership.objects.active(), pk=membership_id, wg=wg
    )
    try:
        services.remove_member(actor=membership, target=target)
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    else:
        messages.success(request, _("%(name)s was removed.") % {"name": target.user})
    return redirect(wg)
