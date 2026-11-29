"""View tests. The isolation tests are the important ones: a user must never
see or change another WG's data through the web app."""

import pytest
from django.urls import reverse

from wgs import services
from wgs.models import Invite, Membership

pytestmark = pytest.mark.django_db


def m(user, wg):
    return Membership.objects.active().get(user=user, wg=wg)


@pytest.fixture
def two_wgs(make_wg):
    wg_a, admin_a, (member_a,) = make_wg(name="WG A", members=1)
    wg_b, admin_b, (member_b,) = make_wg(name="WG B", members=1)
    return {
        "a": (wg_a, admin_a, member_a),
        "b": (wg_b, admin_b, member_b),
    }


# --- anonymous users ---------------------------------------------------------


def test_anonymous_redirected_to_login(client):
    resp = client.get(reverse("wgs:list"))
    assert resp.status_code == 302
    assert reverse("login") in resp.url


def test_anonymous_cannot_open_wg(client, make_wg):
    wg, _, _ = make_wg()
    resp = client.get(reverse("wgs:detail", args=[wg.pk]))
    assert resp.status_code == 302
    assert reverse("login") in resp.url


# --- cross-WG isolation ------------------------------------------------------


def test_list_shows_only_own_wgs(client, two_wgs):
    _wg_a, admin_a, _ = two_wgs["a"]
    client.force_login(admin_a)
    resp = client.get(reverse("wgs:list"))
    assert b"WG A" in resp.content
    assert b"WG B" not in resp.content


def test_list_hides_wg_after_leaving(client, two_wgs):
    wg_a, _admin, member_a = two_wgs["a"]
    services.leave_wg(membership=m(member_a, wg_a))
    client.force_login(member_a)
    resp = client.get(reverse("wgs:list"))
    assert b"WG A" not in resp.content


@pytest.mark.parametrize(
    "method,url_name",
    [
        ("get", "wgs:detail"),
        ("post", "wgs:invite_create"),
        ("post", "wgs:leave"),
    ],
)
def test_outsider_gets_404(client, two_wgs, method, url_name):
    wg_b, _, _ = two_wgs["b"]
    _, admin_a, _ = two_wgs["a"]
    client.force_login(admin_a)
    resp = getattr(client, method)(reverse(url_name, args=[wg_b.pk]))
    assert resp.status_code == 404


def test_outsider_cannot_remove_member(client, two_wgs):
    wg_b, _, member_b = two_wgs["b"]
    _, admin_a, _ = two_wgs["a"]
    client.force_login(admin_a)
    resp = client.post(reverse("wgs:remove_member", args=[wg_b.pk, m(member_b, wg_b).pk]))
    assert resp.status_code == 404
    assert Membership.objects.active().filter(user=member_b, wg=wg_b).exists()


def test_admin_cannot_remove_member_of_other_wg_via_own_url(client, two_wgs):
    """Using your own WG id with someone else's membership id must not work."""
    wg_a, admin_a, _ = two_wgs["a"]
    wg_b, _, member_b = two_wgs["b"]
    client.force_login(admin_a)
    resp = client.post(reverse("wgs:remove_member", args=[wg_a.pk, m(member_b, wg_b).pk]))
    assert resp.status_code == 404
    assert Membership.objects.active().filter(user=member_b, wg=wg_b).exists()


def test_former_member_loses_access(client, two_wgs):
    wg_a, _admin, member_a = two_wgs["a"]
    services.leave_wg(membership=m(member_a, wg_a))
    client.force_login(member_a)
    resp = client.get(reverse("wgs:detail", args=[wg_a.pk]))
    assert resp.status_code == 404


def test_unknown_wg_is_404(client, make_user):
    client.force_login(make_user())
    assert client.get(reverse("wgs:detail", args=[99999])).status_code == 404


# --- roles within a WG -------------------------------------------------------


def test_member_sees_wg_without_invite_controls(client, two_wgs):
    wg_a, admin_a, member_a = two_wgs["a"]
    client.force_login(member_a)
    resp = client.get(reverse("wgs:detail", args=[wg_a.pk]))
    assert resp.status_code == 200
    assert admin_a.name.encode() in resp.content
    assert b"Invite a flatmate" not in resp.content


def test_member_cannot_create_invite(client, two_wgs):
    wg_a, _admin, member_a = two_wgs["a"]
    client.force_login(member_a)
    resp = client.post(reverse("wgs:invite_create", args=[wg_a.pk]))
    assert resp.status_code == 403


def test_member_cannot_remove_admin(client, two_wgs):
    wg_a, admin_a, member_a = two_wgs["a"]
    client.force_login(member_a)
    resp = client.post(reverse("wgs:remove_member", args=[wg_a.pk, m(admin_a, wg_a).pk]))
    assert resp.status_code == 403


def test_get_not_allowed_on_actions(client, two_wgs):
    wg_a, admin_a, _ = two_wgs["a"]
    client.force_login(admin_a)
    assert client.get(reverse("wgs:leave", args=[wg_a.pk])).status_code == 405
    assert client.get(reverse("wgs:invite_create", args=[wg_a.pk])).status_code == 405


# --- happy paths -------------------------------------------------------------


def test_create_wg_via_form(client, make_user):
    user = make_user()
    client.force_login(user)
    resp = client.post(reverse("wgs:list"), {"name": "Kreuzberg WG"})
    membership = Membership.objects.get(user=user)
    assert resp.status_code == 302
    assert resp.url == reverse("wgs:detail", args=[membership.wg.pk])
    assert membership.is_admin


def test_admin_creates_invite_and_sees_link(client, make_wg):
    wg, admin, _ = make_wg()
    client.force_login(admin)
    client.post(reverse("wgs:invite_create", args=[wg.pk]))
    invite = Invite.objects.get(wg=wg)
    resp = client.get(reverse("wgs:detail", args=[wg.pk]))
    assert invite.token.encode() in resp.content


def test_join_flow_for_logged_in_user(client, make_wg, make_user):
    wg, admin, _ = make_wg()
    invite = services.create_invite(membership=m(admin, wg))
    newcomer = make_user()
    client.force_login(newcomer)
    url = reverse("wgs:join", args=[invite.token])
    assert client.get(url).status_code == 200
    resp = client.post(url)
    assert resp.status_code == 302
    assert Membership.objects.active().filter(user=newcomer, wg=wg).exists()


def test_join_redirects_existing_member(client, make_wg):
    wg, admin, _ = make_wg()
    invite = services.create_invite(membership=m(admin, wg))
    client.force_login(admin)
    resp = client.get(reverse("wgs:join", args=[invite.token]))
    assert resp.status_code == 302
    assert resp.url == reverse("wgs:detail", args=[wg.pk])


def test_join_with_invalid_token(client, make_user):
    client.force_login(make_user())
    resp = client.get(reverse("wgs:join", args=["bogus"]))
    assert resp.status_code == 404


def test_join_with_revoked_token(client, make_wg, make_user):
    wg, admin, _ = make_wg()
    old = services.create_invite(membership=m(admin, wg))
    services.create_invite(membership=m(admin, wg))
    newcomer = make_user()
    client.force_login(newcomer)
    resp = client.post(reverse("wgs:join", args=[old.token]))
    assert resp.status_code == 404
    assert not Membership.objects.filter(user=newcomer).exists()


def test_anonymous_invite_goes_through_signup_and_joins(client, make_wg):
    wg, admin, _ = make_wg()
    invite = services.create_invite(membership=m(admin, wg))
    join_url = reverse("wgs:join", args=[invite.token])

    resp = client.get(join_url)
    assert resp.status_code == 302 and reverse("login") in resp.url

    resp = client.post(
        reverse("signup"),
        {
            "email": "new@example.com",
            "name": "Neu",
            "language": "de",
            "password1": "a-long-safe-pass-42",
            "password2": "a-long-safe-pass-42",
            "next": join_url,
        },
    )
    assert resp.status_code == 302 and resp.url == join_url
    client.post(join_url)
    assert Membership.objects.active().filter(user__email="new@example.com", wg=wg).exists()


def test_leave_via_view(client, two_wgs):
    wg_a, _admin, member_a = two_wgs["a"]
    client.force_login(member_a)
    resp = client.post(reverse("wgs:leave", args=[wg_a.pk]))
    assert resp.status_code == 302
    assert not Membership.objects.active().filter(user=member_a, wg=wg_a).exists()


def test_admin_removes_member_via_view(client, two_wgs):
    wg_a, admin_a, member_a = two_wgs["a"]
    client.force_login(admin_a)
    client.post(reverse("wgs:remove_member", args=[wg_a.pk, m(member_a, wg_a).pk]))
    assert not Membership.objects.active().filter(user=member_a, wg=wg_a).exists()


def test_admin_remove_self_shows_error(client, two_wgs):
    wg_a, admin_a, _ = two_wgs["a"]
    client.force_login(admin_a)
    resp = client.post(
        reverse("wgs:remove_member", args=[wg_a.pk, m(admin_a, wg_a).pk]), follow=True
    )
    assert b"Leave WG" in resp.content
    assert m(admin_a, wg_a).is_active
