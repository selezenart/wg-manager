"""Create a demo WG for local development: `python manage.py seed_demo`.

Users anna@example.com, ben@example.com and cem@example.com all get the
password from DEMO_PASSWORD (default: demo-pass-123). Refuses to run with
DEBUG off, so it can never touch a real deployment.
"""

import os
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from chores.models import Chore
from expenses import services as expense_services
from expenses.splits import EQUAL, SHARES
from shopping import services as shopping_services
from shopping.models import ShoppingItem
from wgs import services as wg_services
from wgs.models import WG


class Command(BaseCommand):
    help = "Create demo users, a WG and a few expenses (DEBUG only)."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs with DEBUG=1.")
        password = os.environ.get("DEMO_PASSWORD", "demo-pass-123")
        User = get_user_model()
        people = {}
        for name, lang in [("Anna", "de"), ("Ben", "en"), ("Cem", "de")]:
            email = f"{name.lower()}@example.com"
            user, created = User.objects.get_or_create(
                email=email, defaults={"name": name, "language": lang}
            )
            if created:
                user.set_password(password)
                user.save()
            people[name] = user
        anna, ben, cem = people["Anna"], people["Ben"], people["Cem"]

        existing = WG.objects.filter(name="Altbau (demo)").first()
        if existing:
            self._seed_chores_and_shopping(existing, anna, ben)
            self.stdout.write("Demo WG already exists; added any missing chores and list items.")
            return

        wg = wg_services.create_wg(user=anna, name="Altbau (demo)")
        invite = wg_services.create_invite(membership=anna.memberships.get(wg=wg))
        for user in (ben, cem):
            wg_services.accept_invite(user=user, token=invite.token)

        today = timezone.localdate()
        everyone = [anna.pk, ben.pk, cem.pk]
        for days, payer, desc, cents, kind, split in [
            (12, anna, "Internet (Vodafone)", 3999, EQUAL, everyone),
            (8, ben, "Rewe Wocheneinkauf", 6743, EQUAL, everyone),
            (5, cem, "Putzmittel dm", 1215, EQUAL, everyone),
            (2, anna, "Strom Abschlag", 9000, SHARES, {anna.pk: 2, ben.pk: 1, cem.pk: 1}),
        ]:
            expense_services.create_expense(
                wg=wg, actor=payer, payer=payer, description=desc, amount_cents=cents,
                date=today - timedelta(days=days), split_type=kind, split=split,
            )
        self._seed_chores_and_shopping(wg, anna, ben)
        self.stdout.write(self.style.SUCCESS(
            "Demo WG created. Log in as anna@example.com, ben@example.com or "
            "cem@example.com with DEMO_PASSWORD (default demo-pass-123)."
        ))

    def _seed_chores_and_shopping(self, wg, anna, ben):
        for name, freq in [("Küche", 1), ("Bad", 1), ("Müll & Altglas", 1), ("Fenster", 4)]:
            Chore.objects.get_or_create(wg=wg, name=name, defaults={"frequency_weeks": freq})
        if not ShoppingItem.objects.filter(wg=wg).exists():
            for user, name, qty in [
                (anna, "Hafermilch", "2 l"),
                (ben, "Klopapier", "8 Rollen"),
                (anna, "Spülmittel", ""),
                (ben, "Kaffee", "500 g"),
            ]:
                shopping_services.add_item(wg=wg, actor=user, name=name, quantity=qty)
