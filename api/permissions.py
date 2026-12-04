"""Access checks for the API. Same rule as `wgs.permissions.membership_required`:
non-members and unknown WG ids both get 404, so ids don't reveal which WGs exist."""

from django.http import Http404
from rest_framework.permissions import BasePermission

from wgs.models import WG
from wgs.services import get_active_membership


class IsActiveWGMember(BasePermission):
    """Needs `wg_pk` in the URL. Puts `wg` and `membership` on the view."""

    def has_permission(self, request, view):
        wg = WG.objects.filter(pk=view.kwargs["wg_pk"]).first()
        membership = get_active_membership(request.user, wg) if wg else None
        if membership is None:
            raise Http404
        view.wg = wg
        view.membership = membership
        return True
