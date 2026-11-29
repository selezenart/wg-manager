import pytest
from django.core.management import CommandError, call_command

from expenses.balances import balance_map
from wgs.models import WG

pytestmark = pytest.mark.django_db


def test_seed_demo_refuses_without_debug(settings):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("seed_demo")
    assert not WG.objects.exists()


def test_seed_demo_creates_balanced_wg_once(settings):
    settings.DEBUG = True
    call_command("seed_demo")
    call_command("seed_demo")  # second run changes nothing
    wg = WG.objects.get(name="Altbau (demo)")
    assert wg.memberships.active().count() == 3
    assert wg.expenses.count() == 4
    assert sum(balance_map(wg).values()) == 0
    assert wg.chores.count() == 4
    assert wg.shopping_items.count() == 4
