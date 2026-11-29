"""Business rules for WGs, memberships and invites.

Views stay thin and call these functions, so the rules are tested in one place.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import WG, Invite, Membership


def get_active_membership(user, wg):
    """Return the user's active membership in the WG, or None."""
    if not user.is_authenticated:
        return None
    return Membership.objects.active().filter(user=user, wg=wg).first()


@transaction.atomic
def create_wg(*, user, name):
    wg = WG.objects.create(name=name, created_by=user)
    Membership.objects.create(user=user, wg=wg, role=Membership.Role.ADMIN)
    return wg


@transaction.atomic
def create_invite(*, membership):
    """Create a fresh invite link and revoke any older ones for the WG."""
    if not membership.is_active or not membership.is_admin:
        raise PermissionDenied(_("Only WG admins can invite flatmates."))
    now = timezone.now()
    Invite.objects.filter(wg=membership.wg, expires_at__gt=now).update(expires_at=now)
    return Invite.objects.create(wg=membership.wg, created_by=membership.user)


@transaction.atomic
def accept_invite(*, user, token):
    """Join the invite's WG. Returns (membership, created)."""
    invite = Invite.objects.select_related("wg").filter(token=token).first()
    if invite is None or not invite.is_valid:
        raise ValidationError(_("This invite link is invalid or has expired."))
    existing = get_active_membership(user, invite.wg)
    if existing:
        return existing, False
    membership = Membership.objects.create(user=user, wg=invite.wg)
    return membership, True


def _end_membership(membership):
    membership.left_at = timezone.now()
    membership.save(update_fields=["left_at"])
    wg = membership.wg
    remaining = Membership.objects.active().filter(wg=wg)
    # Never leave a WG with members but no admin: promote the longest-standing member.
    if remaining.exists() and not remaining.filter(role=Membership.Role.ADMIN).exists():
        successor = remaining.order_by("joined_at").first()
        successor.role = Membership.Role.ADMIN
        successor.save(update_fields=["role"])


@transaction.atomic
def leave_wg(*, membership):
    if not membership.is_active:
        raise ValidationError(_("You are not a member of this WG."))
    _end_membership(membership)


@transaction.atomic
def remove_member(*, actor, target):
    """An admin removes another member from the same WG."""
    if actor.wg_id != target.wg_id or not actor.is_active or not actor.is_admin:
        raise PermissionDenied(_("Only WG admins can remove members."))
    if actor.pk == target.pk:
        raise ValidationError(_("Use 'Leave WG' to remove yourself."))
    if not target.is_active:
        raise ValidationError(_("This person is no longer a member."))
    _end_membership(target)
