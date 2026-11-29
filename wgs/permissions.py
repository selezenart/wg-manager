"""Per-WG access checks. Every WG view goes through `membership_required`."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import WG
from .services import get_active_membership


def membership_required(admin=False):
    """Load the WG from `pk` and the user's active membership in it.

    Non-members get 404, not 403, so WG ids don't reveal which WGs exist.
    The view receives `wg` and `membership` keyword arguments instead of `pk`.
    """

    def decorator(view):
        @login_required
        @wraps(view)
        def wrapper(request, pk, *args, **kwargs):
            wg = get_object_or_404(WG, pk=pk)
            membership = get_active_membership(request.user, wg)
            if membership is None:
                raise Http404
            if admin and not membership.is_admin:
                raise PermissionDenied
            return view(request, *args, wg=wg, membership=membership, **kwargs)

        return wrapper

    return decorator
