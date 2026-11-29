import itertools

import pytest

from wgs import services

_counter = itertools.count(1)


@pytest.fixture
def make_user(django_user_model):
    def _make(name=None, email=None, password="test-pass-123"):
        n = next(_counter)
        return django_user_model.objects.create_user(
            email=email or f"user{n}@example.com",
            name=name or f"User {n}",
            password=password,
        )

    return _make


@pytest.fixture
def make_wg(make_user):
    """Create a WG with an admin and optional extra members. Returns (wg, admin, members)."""

    def _make(name="Test WG", members=0):
        admin = make_user()
        wg = services.create_wg(user=admin, name=name)
        others = []
        for _ in range(members):
            user = make_user()
            invite = services.create_invite(membership=admin.memberships.get(wg=wg))
            services.accept_invite(user=user, token=invite.token)
            others.append(user)
        return wg, admin, others

    return _make
