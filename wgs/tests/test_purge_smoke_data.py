from datetime import date
from io import StringIO
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
from django.core.management import CommandError, call_command

from accounts.services import delete_account
from chores.models import Absence, week_start
from expenses import services as expense_services
from expenses.models import Expense
from wgs import services
from wgs.models import WG, Membership

pytestmark = pytest.mark.django_db
User = get_user_model()


@pytest.fixture(autouse=True)
def _media_in_tmp(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def join(admin, wg, user):
    invite = services.create_invite(membership=Membership.objects.get(user=admin, wg=wg))
    services.accept_invite(user=user, token=invite.token)


def add_expense(wg, payer, people, receipt=False):
    return expense_services.create_expense(
        wg=wg, actor=payer, payer=payer, description="x", amount_cents=1000,
        date=date(2026, 12, 1), split_type="equal", split=[p.pk for p in people],
        receipt=ContentFile(b"\x89PNG", name="r.png") if receipt else None,
    )


@pytest.fixture
def smoke(make_user):
    """What one run of deploy/live_smoke.py leaves behind."""
    anna = make_user(email="anna-a1b2c3@smoke.invalid")
    ben = make_user(email="ben-a1b2c3@smoke.invalid")
    cem = make_user(email="cem-a1b2c3@smoke.invalid")
    wg = services.create_wg(user=anna, name="Smoke WG a1b2c3")
    join(anna, wg, ben)
    join(anna, wg, cem)
    expense = add_expense(wg, anna, [anna, ben], receipt=True)
    expense_services.record_settlement(
        wg=wg, actor=ben, from_user=ben, to_user=anna, amount_cents=500
    )
    delete_account(cem)  # Cem deleted himself during the run
    cem.refresh_from_db()
    return wg, anna, ben, cem, expense


def run(*args):
    out = StringIO()
    call_command("purge_smoke_data", *args, stdout=out)
    return out.getvalue()


def test_dry_run_lists_and_changes_nothing(smoke):
    wg, anna, ben, cem, _ = smoke
    output = run()
    assert "Smoke WG a1b2c3" in output
    assert "anna-a1b2c3@smoke.invalid" in output and cem.email in output
    assert "Receipt files: 1" in output and "Dry run" in output
    assert WG.objects.filter(pk=wg.pk).exists()
    assert User.objects.filter(pk__in=[anna.pk, ben.pk, cem.pk]).count() == 3


def test_deletes_the_run(smoke):
    wg, anna, ben, cem, expense = smoke
    storage = Expense._meta.get_field("receipt").storage
    name = expense.receipt.name
    output = run("--yes")
    assert "Deleted 1 WGs, 3 accounts, 1 receipt files." in output
    assert not WG.objects.filter(pk=wg.pk).exists()
    assert not User.objects.filter(pk__in=[anna.pk, ben.pk, cem.pk]).exists()
    assert not storage.exists(name)


def test_real_person_in_the_test_wg_keeps_their_account(smoke, make_wg):
    wg, anna, *_ = smoke
    real_wg, real_admin, (real_member,) = make_wg(name="Real WG", members=1)
    real_expense = add_expense(real_wg, real_admin, [real_admin, real_member], receipt=True)
    join(anna, wg, real_member)  # someone joined the test WG from their phone
    run("--yes")
    assert User.objects.filter(pk=real_member.pk).exists()
    assert Membership.objects.filter(user=real_member, wg=real_wg).exists()
    storage = Expense._meta.get_field("receipt").storage
    assert storage.exists(real_expense.receipt.name)  # real receipts stay


def test_test_account_that_joined_a_real_wg_is_kept(smoke, make_wg):
    _, _, ben, *_ = smoke
    real_wg, real_admin, _ = make_wg(name="Real WG")
    join(real_admin, real_wg, ben)  # no expenses there: nothing would protect him
    output = run("--yes")
    assert "Kept, also in other WGs: ben-a1b2c3@smoke.invalid" in output
    assert Membership.objects.filter(user=ben, wg=real_wg).exists()


def test_deleted_real_account_with_history_is_kept(smoke, make_wg):
    """A real flatmate who deleted their account: their old membership and
    away weeks still shape the Putzplan fairness of the real WG."""
    real_wg, real_admin, (former,) = make_wg(name="Real WG", members=1)
    Absence.objects.create(wg=real_wg, user=former, week=week_start())
    delete_account(former)
    run("--yes")
    assert User.objects.filter(pk=former.pk).exists()
    assert Membership.objects.filter(user=former, wg=real_wg).exists()


@pytest.mark.parametrize(
    "email",
    [
        "x@smoke.invalid",  # anyone could register this
        "anna-a1b2c3@smoke.invalid.com",
        "anna-a1b2c3@notsmoke.invalid",
        "dora-a1b2c3@smoke.invalid",
        "anna-a1b2c@smoke.invalid",
    ],
)
def test_lookalike_accounts_are_never_touched(make_user, email):
    user = make_user(email=email)
    wg = services.create_wg(user=user, name="Smoke WG a1b2c3")
    run("--yes")
    assert User.objects.filter(pk=user.pk).exists()
    assert WG.objects.filter(pk=wg.pk).exists()


def test_test_account_wg_with_another_name_is_kept(make_user):
    anna = make_user(email="anna-a1b2c3@smoke.invalid")
    wg = services.create_wg(user=anna, name="Our real flat")
    output = run("--yes")
    assert WG.objects.filter(pk=wg.pk).exists()
    assert "Kept, also in other WGs: anna-a1b2c3@smoke.invalid" in output


def test_storage_failure_is_reported(smoke):
    with mock.patch.object(FileSystemStorage, "delete", side_effect=OSError("down")):
        with pytest.raises(CommandError, match="Could not delete receipt files"):
            run("--yes")
    assert not WG.objects.filter(name="Smoke WG a1b2c3").exists()
