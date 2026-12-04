from datetime import timedelta

import pytest
from django.utils import timezone

from chores.models import Chore, week_start
from expenses.models import Expense, ExpenseShare, Settlement
from wgs.models import Membership


@pytest.fixture(autouse=True)
def _site(settings):
    settings.SITE_URL = "http://wg.test"


@pytest.fixture
def flat(make_wg):
    """Anna (admin), Ben and Cem, who all moved in a year ago."""
    wg, anna, (ben, cem) = make_wg(name="Altbau", members=2)
    for user, name in ((anna, "Anna"), (ben, "Ben"), (cem, "Cem")):
        user.name = name
        user.save(update_fields=["name"])
    Membership.objects.filter(wg=wg).update(joined_at=timezone.now() - timedelta(days=365))
    return wg, anna, ben, cem


@pytest.fixture
def make_chore():
    def _make(wg, name="Bad"):
        return Chore.objects.create(wg=wg, name=name, start_week=week_start())

    return _make


@pytest.fixture
def make_debt():
    """`payer` paid `amount` cents `days_ago` days ago, split equally across `users`."""

    def _make(wg, payer, users, amount=3000, days_ago=20):
        expense = Expense.objects.create(
            wg=wg,
            payer=payer,
            amount_cents=amount,
            description="Strom",
            date=timezone.localdate() - timedelta(days=days_ago),
            created_by=payer,
        )
        for user in users:
            ExpenseShare.objects.create(
                expense=expense, user=user, amount_cents=amount // len(users)
            )
        return expense

    return _make


@pytest.fixture
def make_settlement():
    def _make(wg, from_user, to_user, amount=100, days_ago=0):
        return Settlement.objects.create(
            wg=wg,
            from_user=from_user,
            to_user=to_user,
            amount_cents=amount,
            paid_at=timezone.now() - timedelta(days=days_ago),
            created_by=from_user,
        )

    return _make
