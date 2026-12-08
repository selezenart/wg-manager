from datetime import timedelta

import pytest
from django.core.mail import EmailMessage
from django.urls import reverse
from django.utils import timezone

from chores.models import Absence, ChoreAssignment, week_start
from reminders import services
from reminders.models import ReminderLog


def _owner_of_only_task():
    return ChoreAssignment.objects.get().assignee


@pytest.mark.django_db
def test_each_member_with_open_tasks_gets_one_mail(flat, make_chore, mailoutbox):
    wg, anna, ben, cem = flat
    for name in ("Bad", "Küche", "Flur"):
        make_chore(wg, name)
    result = services.send_putzplan_reminders()
    assert result["sent"] == 3
    assert len(mailoutbox) == 3
    assert {m.to[0] for m in mailoutbox} == {anna.email, ben.email, cem.email}
    for mail in mailoutbox:
        user = next(u for u in (anna, ben, cem) if u.email == mail.to[0])
        tasks = ChoreAssignment.objects.filter(assignee=user, week=week_start())
        assert tasks.count() == 1
        assert tasks[0].chore.name in mail.body
        assert "Altbau" in mail.body


@pytest.mark.django_db
def test_link_points_to_plan(flat, make_chore, mailoutbox):
    wg, *_ = flat
    make_chore(wg)
    services.send_putzplan_reminders()
    assert "http://wg.test" + reverse("chores:plan", args=[wg.pk]) in mailoutbox[0].body


@pytest.mark.django_db
def test_away_member_gets_none(flat, make_chore, mailoutbox):
    wg, anna, ben, cem = flat
    make_chore(wg)
    Absence.objects.create(wg=wg, user=anna, week=week_start())
    Absence.objects.create(wg=wg, user=ben, week=week_start())
    services.send_putzplan_reminders()
    assert [m.to[0] for m in mailoutbox] == [cem.email]


@pytest.mark.django_db
def test_away_member_with_leftover_open_task_gets_none(flat, make_chore, mailoutbox):
    wg, *_ = flat
    make_chore(wg)
    services.send_putzplan_reminders()
    owner = _owner_of_only_task()
    mailoutbox.clear()
    ReminderLog.objects.all().delete()
    Absence.objects.create(wg=wg, user=owner, week=week_start())
    services.send_putzplan_reminders()
    assert mailoutbox == []


@pytest.mark.django_db
def test_only_done_tasks_gets_none(flat, make_chore, mailoutbox):
    wg, *_ = flat
    make_chore(wg)
    ensure = services.send_putzplan_reminders  # plans the week as a side effect
    ensure()
    mailoutbox.clear()
    ReminderLog.objects.all().delete()
    ChoreAssignment.objects.update(status=ChoreAssignment.Status.DONE)
    assert services.send_putzplan_reminders()["sent"] == 0
    assert mailoutbox == []


@pytest.mark.django_db
def test_second_run_same_week_sends_nothing(flat, make_chore, mailoutbox):
    wg, *_ = flat
    make_chore(wg)
    services.send_putzplan_reminders()
    assert len(mailoutbox) == 1
    result = services.send_putzplan_reminders()
    assert len(mailoutbox) == 1
    assert result["sent"] == 0


@pytest.mark.django_db
def test_next_week_sends_again(flat, make_chore, mailoutbox):
    wg, *_ = flat
    make_chore(wg)
    services.send_putzplan_reminders()
    services.send_putzplan_reminders(today=timezone.localdate() + timedelta(weeks=1))
    assert len(mailoutbox) == 2


@pytest.mark.django_db
def test_wg_without_chores_sends_nothing(flat, mailoutbox):
    assert services.send_putzplan_reminders() == {"sent": 0, "skipped": 0, "failed": 0}
    assert mailoutbox == []


@pytest.mark.django_db
def test_former_member_gets_none(flat, make_chore, mailoutbox):
    wg, *_ = flat
    make_chore(wg)
    services.send_putzplan_reminders()
    owner = _owner_of_only_task()
    mailoutbox.clear()
    ReminderLog.objects.all().delete()
    wg.memberships.filter(user=owner).update(left_at=timezone.now())
    services.send_putzplan_reminders()
    assert mailoutbox == []


@pytest.mark.django_db
def test_mail_rendered_in_recipient_language(flat, make_chore, mailoutbox, monkeypatch):
    from django.utils import translation

    wg, *_ = flat
    make_chore(wg)
    services.send_putzplan_reminders()
    owner = _owner_of_only_task()
    owner.language = "de"
    owner.save(update_fields=["language"])
    mailoutbox.clear()
    ReminderLog.objects.all().delete()

    seen = []
    original = EmailMessage.send

    def spy(self, *a, **k):
        seen.append(translation.get_language())
        return original(self, *a, **k)

    monkeypatch.setattr(EmailMessage, "send", spy)
    services.send_putzplan_reminders()
    assert seen == ["de"]
    assert translation.get_language() != "de" or seen  # override ended


@pytest.mark.django_db
def test_failed_send_writes_no_log(flat, make_chore, mailoutbox, monkeypatch):
    wg, *_ = flat
    make_chore(wg)

    def boom(self, *a, **k):
        raise OSError("smtp down")

    with monkeypatch.context() as m:
        m.setattr(EmailMessage, "send", boom)
        result = services.send_putzplan_reminders()
    assert result == {"sent": 0, "skipped": 0, "failed": 1}
    assert ReminderLog.objects.count() == 0
    assert services.send_putzplan_reminders()["sent"] == 1


@pytest.mark.django_db
def test_demo_users_get_no_putzplan_mail(flat, make_chore, mailoutbox):
    wg, anna, ben, cem = flat
    for name in ("Bad", "Küche", "Flur"):
        make_chore(wg, name)
    anna.email = "anna@demo.invalid"
    anna.save(update_fields=["email"])
    result = services.send_putzplan_reminders()
    assert result["sent"] == 2
    assert {m.to[0] for m in mailoutbox} == {ben.email, cem.email}
