from datetime import date, timedelta

import pytest
from django.db.models import QuerySet
from django.utils import timezone

from reminders import services
from reminders.models import ReminderLog


@pytest.mark.django_db
def test_settlement_after_today_does_not_suppress(flat, make_debt, make_settlement, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=60)
    make_settlement(wg, ben, anna, amount=100, days_ago=0)
    services.send_debt_reminders(today=timezone.localdate() - timedelta(days=3))
    assert len(mailoutbox) == 1


@pytest.mark.django_db
def test_settlement_exactly_14_days_before_today_suppresses(
    flat, make_debt, make_settlement, mailoutbox
):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=60)
    make_settlement(wg, ben, anna, amount=100, days_ago=14)
    services.send_debt_reminders()
    assert mailoutbox == []


@pytest.mark.django_db
def test_settlement_15_days_before_today_does_not_suppress(
    flat, make_debt, make_settlement, mailoutbox
):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=60)
    make_settlement(wg, ben, anna, amount=100, days_ago=15)
    services.send_debt_reminders()
    assert len(mailoutbox) == 1


@pytest.mark.django_db
def test_debt_year_boundary(flat, make_debt, mailoutbox):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=60)
    services.send_debt_reminders(today=date(2026, 12, 31))  # 2026-W53
    services.send_debt_reminders(today=date(2027, 1, 1))  # still 2026-W53
    assert len(mailoutbox) == 1
    assert ReminderLog.objects.get().period == "2026-W53"
    services.send_debt_reminders(today=date(2027, 1, 4))  # 2027-W01
    assert len(mailoutbox) == 2


@pytest.mark.django_db
def test_putzplan_year_boundary_same_iso_week(flat, make_chore, mailoutbox):
    wg, *_ = flat
    make_chore(wg)
    services.send_putzplan_reminders(today=date(2026, 12, 31))
    services.send_putzplan_reminders(today=date(2027, 1, 2))
    assert len(mailoutbox) == 1
    assert ReminderLog.objects.get().period == "2026-W53"
    services.send_putzplan_reminders(today=date(2027, 1, 4))
    assert len(mailoutbox) == 2


@pytest.mark.django_db
def test_parallel_run_logged_first_is_skipped(flat, make_debt, mailoutbox, monkeypatch):
    wg, anna, ben, cem = flat
    make_debt(wg, anna, [anna, ben], days_ago=20)
    services.send_debt_reminders()
    mailoutbox.clear()
    real_exists = QuerySet.exists

    def blind(self):
        if self.model is ReminderLog:
            return False
        return real_exists(self)

    monkeypatch.setattr(QuerySet, "exists", blind)
    result = services.send_debt_reminders()
    assert result == {"sent": 0, "skipped": 1, "failed": 0}
    assert mailoutbox == []
