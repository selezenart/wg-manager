from datetime import timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.utils import timezone

from wgs import services
from wgs.models import Invite, Membership

pytestmark = pytest.mark.django_db


def membership(user, wg):
    return Membership.objects.active().get(user=user, wg=wg)


def test_create_wg_makes_creator_admin(make_user):
    user = make_user()
    wg = services.create_wg(user=user, name="Altbau")
    m = membership(user, wg)
    assert m.is_admin
    assert wg.created_by == user


def test_only_admin_can_create_invite(make_wg):
    wg, _admin, (member,) = make_wg(members=1)
    with pytest.raises(PermissionDenied):
        services.create_invite(membership=membership(member, wg))


def test_new_invite_revokes_older_ones(make_wg):
    wg, admin, _ = make_wg()
    first = services.create_invite(membership=membership(admin, wg))
    second = services.create_invite(membership=membership(admin, wg))
    first.refresh_from_db()
    assert not first.is_valid
    assert second.is_valid


def test_invite_expires_after_ttl(make_wg, settings):
    wg, admin, _ = make_wg()
    invite = services.create_invite(membership=membership(admin, wg))
    expected = timezone.now() + timedelta(days=settings.INVITE_TTL_DAYS)
    assert abs((invite.expires_at - expected).total_seconds()) < 5


def test_accept_expired_invite_fails(make_wg, make_user):
    wg, admin, _ = make_wg()
    invite = services.create_invite(membership=membership(admin, wg))
    Invite.objects.filter(pk=invite.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(ValidationError):
        services.accept_invite(user=make_user(), token=invite.token)


def test_accept_unknown_token_fails(make_user):
    with pytest.raises(ValidationError):
        services.accept_invite(user=make_user(), token="nope")


def test_accept_invite_twice_does_not_duplicate(make_wg, make_user):
    wg, admin, _ = make_wg()
    invite = services.create_invite(membership=membership(admin, wg))
    user = make_user()
    _, created_first = services.accept_invite(user=user, token=invite.token)
    _, created_second = services.accept_invite(user=user, token=invite.token)
    assert created_first and not created_second
    assert Membership.objects.active().filter(user=user, wg=wg).count() == 1


def test_db_forbids_two_active_memberships(make_wg):
    wg, admin, _ = make_wg()
    with pytest.raises(IntegrityError):
        Membership.objects.create(user=admin, wg=wg)


def test_user_can_be_in_several_wgs(make_user):
    user = make_user()
    services.create_wg(user=user, name="One")
    services.create_wg(user=user, name="Two")
    assert Membership.objects.active().filter(user=user).count() == 2


def test_rejoin_after_leaving_creates_new_membership(make_wg):
    wg, admin, (member,) = make_wg(members=1)
    services.leave_wg(membership=membership(member, wg))
    invite = services.create_invite(membership=membership(admin, wg))
    _, created = services.accept_invite(user=member, token=invite.token)
    assert created
    assert Membership.objects.filter(user=member, wg=wg).count() == 2


def test_leaving_keeps_history(make_wg):
    wg, _admin, (member,) = make_wg(members=1)
    m = membership(member, wg)
    services.leave_wg(membership=m)
    m.refresh_from_db()
    assert m.left_at is not None


def test_leave_twice_fails(make_wg):
    wg, _admin, (member,) = make_wg(members=1)
    m = membership(member, wg)
    services.leave_wg(membership=m)
    with pytest.raises(ValidationError):
        services.leave_wg(membership=m)


def test_last_admin_leaving_promotes_longest_member(make_wg):
    wg, admin, (first, _second) = make_wg(members=2)
    services.leave_wg(membership=membership(admin, wg))
    assert membership(first, wg).is_admin


def test_admin_leaving_with_other_admin_promotes_nobody(make_wg):
    wg, admin, (first, second) = make_wg(members=2)
    Membership.objects.filter(user=second, wg=wg).update(role=Membership.Role.ADMIN)
    services.leave_wg(membership=membership(admin, wg))
    assert not membership(first, wg).is_admin


def test_admin_removes_member(make_wg):
    wg, admin, (member,) = make_wg(members=1)
    services.remove_member(actor=membership(admin, wg), target=membership(member, wg))
    assert not Membership.objects.active().filter(user=member, wg=wg).exists()


def test_member_cannot_remove_others(make_wg):
    wg, admin, (member,) = make_wg(members=1)
    with pytest.raises(PermissionDenied):
        services.remove_member(actor=membership(member, wg), target=membership(admin, wg))


def test_admin_cannot_remove_member_of_other_wg(make_wg):
    wg_a, admin_a, _ = make_wg(name="A")
    wg_b, _admin_b, (member_b,) = make_wg(name="B", members=1)
    with pytest.raises(PermissionDenied):
        services.remove_member(actor=membership(admin_a, wg_a), target=membership(member_b, wg_b))


def test_admin_cannot_remove_self(make_wg):
    wg, admin, _ = make_wg()
    m = membership(admin, wg)
    with pytest.raises(ValidationError):
        services.remove_member(actor=m, target=m)


def test_cannot_remove_former_member(make_wg):
    wg, admin, (member,) = make_wg(members=1)
    target = membership(member, wg)
    services.leave_wg(membership=target)
    with pytest.raises(ValidationError):
        services.remove_member(actor=membership(admin, wg), target=target)
