from datetime import timedelta

import pytest
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils import timezone

from reminders import services
from reminders.models import ReminderLog
from reminders.tasks import send_debt_reminders, send_putzplan_reminders


@pytest.mark.django_db
def test_old_debt_gets_mail_with_amount_and_transfer(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben, cem], amount=3000, days_ago=20)
    result = services.send_debt_reminders()
    assert result["sent"] == 2
    assert {m.to[0] for m in mailoutbox} == {ben.email, cem.email}
    mail = next(m for m in mailoutbox if m.to[0] == ben.email)
    assert "10.00 €" in mail.body
    assert "Anna" in mail.body
    assert "http://wg.test" + reverse("expenses:settle", args=[wg.pk]) in mail.body


@pytest.mark.django_db
def test_recent_debt_gets_none(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben, cem], days_ago=13)
    assert services.send_debt_reminders()["sent"] == 0
    assert mailoutbox == []


@pytest.mark.django_db
def test_exactly_14_days_counts(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=14)
    assert services.send_debt_reminders()["sent"] == 1


@pytest.mark.django_db
def test_recent_settlement_suppresses(flat, make_debt, make_settlement, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben, cem], amount=3000, days_ago=20)
    make_settlement(wg, ben, anna, amount=100, days_ago=3)
    services.send_debt_reminders()
    assert [m.to[0] for m in mailoutbox] == [cem.email]


@pytest.mark.django_db
def test_old_settlement_does_not_suppress(flat, make_debt, make_settlement, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben, cem], amount=3000, days_ago=30)
    make_settlement(wg, ben, anna, amount=100, days_ago=20)
    services.send_debt_reminders()
    assert ben.email in [m.to[0] for m in mailoutbox]


@pytest.mark.django_db
def test_deleted_settlement_does_not_suppress(flat, make_debt, make_settlement, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben, cem], days_ago=20)
    s = make_settlement(wg, ben, anna, amount=100, days_ago=1)
    s.deleted_at = timezone.now()
    s.save()
    services.send_debt_reminders()
    assert ben.email in [m.to[0] for m in mailoutbox]


@pytest.mark.django_db
def test_settled_person_gets_none(flat, make_debt, make_settlement, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], amount=3000, days_ago=20)
    make_settlement(wg, ben, anna, amount=1500, days_ago=15)
    services.send_debt_reminders()
    assert mailoutbox == []


@pytest.mark.django_db
def test_deleted_expense_ignored(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    e = make_debt(wg, anna, [anna, ben], days_ago=20)
    e.deleted_at = timezone.now()
    e.save()
    services.send_debt_reminders()
    assert mailoutbox == []


@pytest.mark.django_db
def test_creditor_gets_none(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=20)
    services.send_debt_reminders()
    assert anna.email not in [m.to[0] for m in mailoutbox]


@pytest.mark.django_db
def test_once_per_week(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=20)
    services.send_debt_reminders()
    again = services.send_debt_reminders()
    assert len(mailoutbox) == 1
    assert again["sent"] == 0
    services.send_debt_reminders(today=timezone.localdate() + timedelta(weeks=1))
    assert len(mailoutbox) == 2


@pytest.mark.django_db
def test_former_member_included_inactive_excluded(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben, cem], days_ago=20)
    wg.memberships.filter(user=ben).update(left_at=timezone.now())
    cem.is_active = False
    cem.save(update_fields=["is_active"])
    services.send_debt_reminders()
    assert [m.to[0] for m in mailoutbox] == [ben.email]


@pytest.mark.django_db
def test_german_user_gets_german_money(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    ben.language = "de"
    ben.save(update_fields=["language"])
    make_debt(wg, anna, [anna, ben], amount=2500, days_ago=20)
    services.send_debt_reminders()
    assert "12,50 €" in mailoutbox[0].body


@pytest.mark.django_db
def test_failed_send_writes_no_log(flat, make_debt, mailoutbox, monkeypatch):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=20)

    def boom(self, *a, **k):
        raise OSError("smtp down")

    with monkeypatch.context() as m:
        m.setattr(EmailMessage, "send", boom)
        assert services.send_debt_reminders() == {"sent": 0, "skipped": 0, "failed": 1}
    assert ReminderLog.objects.count() == 0
    assert services.send_debt_reminders()["sent"] == 1


@pytest.mark.django_db
def test_tasks_return_counts(flat, make_chore, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_chore(wg)
    make_debt(wg, anna, [anna, ben], days_ago=20)
    assert send_putzplan_reminders()["sent"] == 1
    assert send_debt_reminders() == {"sent": 1, "skipped": 0, "failed": 0}
    assert send_debt_reminders()["skipped"] == 1


@pytest.mark.django_db
def test_log_str_and_admin(admin_client, flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=20)
    services.send_debt_reminders()
    assert "debt" in str(ReminderLog.objects.get())
    assert admin_client.get("/admin/reminders/reminderlog/").status_code == 200


@pytest.mark.django_db
def test_demo_users_get_no_debt_mail(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    ben.email = "ben@demo.invalid"
    ben.save(update_fields=["email"])
    make_debt(wg, anna, [anna, ben, cem], amount=3000, days_ago=20)
    services.send_debt_reminders()
    assert [m.to[0] for m in mailoutbox] == [cem.email]
