"""The German translation is compiled and used for German-speaking users."""

import pytest
from django.urls import reverse
from django.utils import translation

from expenses.money import parse_euro

pytestmark = pytest.mark.django_db


@pytest.fixture
def german(make_wg):
    wg, anna, (ben,) = make_wg(name="Altbau", members=1)
    anna.language = "de"
    anna.save(update_fields=["language"])
    return wg, anna, ben


@pytest.mark.parametrize(
    "url_name,needle",
    [
        ("wgs:list", "Deine WGs"),
        ("wgs:detail", "Mitbewohner*innen"),
        ("expenses:list", "Ausgabe eintragen"),
        ("expenses:create", "Bezahlt von"),
        ("expenses:settle", "Abrechnen"),
        ("expenses:recurring", "Monatliche Kosten"),
        ("chores:plan", "Ich bin diese Woche weg"),
        ("shopping:list", "Einkaufsliste"),
    ],
)
def test_pages_are_german(client, german, url_name, needle):
    wg, anna, _ = german
    client.force_login(anna)
    args = [] if url_name == "wgs:list" else [wg.pk]
    page = client.get(reverse(url_name, args=args)).content.decode()
    assert needle in page
    assert '<html lang="de">' in page


def test_english_user_still_gets_english(client, german):
    wg, _, ben = german
    client.force_login(ben)
    page = client.get(reverse("wgs:detail", args=[wg.pk])).content.decode()
    assert "Flatmates" in page


def test_form_errors_in_german(client, german):
    wg, anna, ben = german
    client.force_login(anna)
    data = {
        "description": "Pizza", "amount": "30,00", "date": "2026-12-01", "payer": anna.pk,
        "split_type": "exact", f"exact_{anna.pk}": "20", f"exact_{ben.pk}": "9,99",
        f"in_{anna.pk}": "on", f"weight_{anna.pk}": "1", f"weight_{ben.pk}": "1",
    }
    resp = client.post(reverse("expenses:create", args=[wg.pk]), data)
    error = resp.context["form"].errors["split_type"][0]
    assert error == (
        "Die Beträge ergeben 29,99 €, der Gesamtbetrag ist aber 30,00 €. Es fehlen noch 0,01 €."
    )


def test_amount_parse_error_in_german():
    with translation.override("de"), pytest.raises(ValueError, match="Gib einen Betrag"):
        parse_euro("viel")


def test_reminder_mail_in_german(german, mailoutbox):
    from chores.models import Chore, week_start
    from reminders.services import send_putzplan_reminders

    wg, anna, ben = german
    Chore.objects.create(wg=wg, name="Bad", start_week=week_start())
    Chore.objects.create(wg=wg, name="Küche", start_week=week_start())
    send_putzplan_reminders()
    to_anna = next(m for m in mailoutbox if m.to == [anna.email])
    to_ben = next(m for m in mailoutbox if m.to == [ben.email])
    assert to_anna.subject == "Putzplan diese Woche in Altbau"
    assert "das sind diese Woche deine Aufgaben" in to_anna.body
    assert to_ben.subject == "Putzplan this week in Altbau"


@pytest.mark.parametrize(
    "url_name,needle",
    [
        ("privacy", "Was wir speichern"),
        ("account_delete", "Mein Konto löschen"),
    ],
)
def test_gdpr_pages_are_german(client, german, url_name, needle):
    _, anna, _ = german
    client.force_login(anna)
    page = client.get(reverse(url_name)).content.decode()
    assert needle in page
    assert "Datenschutz" in page  # footer link


def test_no_fuzzy_guesses_shipped():
    """makemessages pre-fills new strings with similar old translations; none may ship."""
    with translation.override("de"):
        assert translation.gettext("Delete account") == "Konto löschen"
        assert translation.gettext("Why") == "Warum"
