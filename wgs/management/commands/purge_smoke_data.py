"""Remove the accounts and WGs that deploy/live_smoke.py creates.

    python manage.py purge_smoke_data          # dry run: list what would go
    python manage.py purge_smoke_data --yes    # delete it

Strict on purpose, because it runs against the production database:

* Test accounts must match exactly what the script creates:
  `<anna|ben|cem|olga>-<6 hex chars>@smoke.invalid`. Signup has no e-mail
  check, so the domain alone is not enough.
* Test WGs must be created by such an account AND be named
  `Smoke WG <6 hex chars>`. Everything inside them goes, with its receipt
  files. A real person who joined one keeps their account.
* A test account that still belongs (now or in the past) to any other WG is
  kept and reported: deleting it would cascade into that WG's history.
* Accounts a test flatmate deleted during the run (anonymised to
  deleted-<id>@invalid.example) are removed only if every WG they ever
  belonged to is one of the test WGs being removed.
"""

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import ProtectedError

from expenses.models import Expense
from wgs.models import WG, Membership

SMOKE_EMAIL = r"^(anna|ben|cem|olga)-[0-9a-f]{6}@smoke\.invalid$"
SMOKE_WG_NAME = r"^Smoke WG [0-9a-f]{6}$"
DELETED_EMAIL = r"^deleted-[0-9]+@invalid\.example$"


def plan():
    """Work out what would be deleted, without changing anything."""
    User = get_user_model()
    smoke_users = User.objects.filter(email__regex=SMOKE_EMAIL)
    wgs = WG.objects.filter(created_by__in=smoke_users, name__regex=SMOKE_WG_NAME)
    wg_ids = set(wgs.values_list("pk", flat=True))

    def only_in_test_wgs(user):
        ever = set(Membership.objects.filter(user=user).values_list("wg_id", flat=True))
        return ever <= wg_ids

    users, kept = [], []
    for user in smoke_users:
        (users if only_in_test_wgs(user) else kept).append(user)
    # Deleted (anonymised) accounts that only ever belonged to the test WGs.
    deleted = [
        u
        for u in User.objects.filter(is_active=False, email__regex=DELETED_EMAIL)
        if Membership.objects.filter(user=u).exists() and only_in_test_wgs(u)
    ]
    receipts = list(
        Expense.objects.filter(wg__in=wgs).exclude(receipt="").values_list("receipt", flat=True)
    )
    return wgs, users + deleted, kept, receipts


class Command(BaseCommand):
    help = "Delete the test accounts and WGs created by deploy/live_smoke.py."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Actually delete.")

    def handle(self, *args, yes=False, **options):
        wgs, users, kept, receipts = plan()
        out = self.stdout.write
        out(f"WGs ({wgs.count()}): " + (", ".join(w.name for w in wgs) or "-"))
        out(f"Accounts ({len(users)}): " + (", ".join(u.email for u in users) or "-"))
        out(f"Receipt files: {len(receipts)}")
        if kept:
            out(self.style.WARNING(
                "Kept, also in other WGs: " + ", ".join(u.email for u in kept)
            ))
        if not yes:
            out("Dry run. Add --yes to delete.")
            return

        with transaction.atomic():
            wg_count = wgs.count()
            # Deleting the WGs first removes their expenses, payments and tasks,
            # which would otherwise protect the accounts from deletion.
            wgs.delete()
            removed, protected = 0, []
            for user in users:
                try:
                    with transaction.atomic():
                        user.delete()
                    removed += 1
                except ProtectedError:
                    protected.append(user.email)

        storage = Expense._meta.get_field("receipt").storage
        failed = []
        for name in receipts:
            try:
                storage.delete(name)
            except Exception as exc:  # noqa: BLE001 - report every file that failed
                failed.append(f"{name} ({exc.__class__.__name__})")

        out(self.style.SUCCESS(
            f"Deleted {wg_count} WGs, {removed} accounts, "
            f"{len(receipts) - len(failed)} receipt files."
        ))
        if protected:
            out(self.style.WARNING("Kept, still referenced: " + ", ".join(protected)))
        if failed:
            raise CommandError("Could not delete receipt files: " + "; ".join(failed))
