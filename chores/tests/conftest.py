from datetime import timedelta

import pytest
from django.utils import timezone

from chores.models import week_start
from wgs.models import Membership

THIS_WEEK = week_start()


def weeks_ago(n):
    return THIS_WEEK - timedelta(weeks=n)


@pytest.fixture
def flat(make_wg):
    """Anna (admin), Ben and Cem, who all moved in a year ago."""
    wg, anna, (ben, cem) = make_wg(name="Altbau", members=2)
    for user, name in ((anna, "Anna"), (ben, "Ben"), (cem, "Cem")):
        user.name = name
        user.save(update_fields=["name"])
    Membership.objects.filter(wg=wg).update(joined_at=timezone.now() - timedelta(days=365))
    return wg, anna, ben, cem
