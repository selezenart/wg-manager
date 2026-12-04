import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from chores import services as chore_services
from chores.models import ChoreAssignment, week_start
from expenses import services as expense_services
from expenses.splits import EQUAL
from shopping import services as shopping_services


@pytest.fixture
def client_for():
    def _client(user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    return _client


@pytest.fixture
def flat(make_wg):
    """WG with admin + two members."""
    wg, admin, (ben, cem) = make_wg(name="Altbau", members=2)
    return wg, admin, ben, cem


@pytest.fixture
def other(make_wg):
    """A second WG whose members are strangers to `flat`."""
    wg, admin, (member,) = make_wg(name="Other", members=1)
    return wg, admin, member


@pytest.fixture
def make_expense():
    def _make(wg, payer, cents=3000, members=None):
        members = members or [m.user for m in wg.active_memberships()]
        return expense_services.create_expense(
            wg=wg,
            actor=payer,
            payer=payer,
            description="Groceries",
            amount_cents=cents,
            date=timezone.localdate(),
            split_type=EQUAL,
            split=[u.pk for u in members],
        )

    return _make


@pytest.fixture
def make_assignment():
    def _make(wg, actor, week=None):
        chore = chore_services.create_chore(wg=wg, actor=actor, name="Bad", frequency_weeks=1)
        chore_services.ensure_week(wg, week_start())
        return ChoreAssignment.objects.get(chore=chore, week=week_start())

    return _make


@pytest.fixture
def make_item():
    def _make(wg, actor, name="Milk"):
        return shopping_services.add_item(wg=wg, actor=actor, name=name)

    return _make
