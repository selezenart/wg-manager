from datetime import timedelta

import pytest
from django.urls import reverse

from chores.models import Absence, Chore, ChoreAssignment

from .conftest import THIS_WEEK, weeks_ago

pytestmark = pytest.mark.django_db


@pytest.fixture
def planned(flat, client):
    wg, anna, ben, cem = flat
    for name in ("Bad", "Küche", "Müll"):
        Chore.objects.create(wg=wg, name=name, start_week=weeks_ago(10))
    client.force_login(anna)
    client.get(reverse("chores:plan", args=[wg.pk]))
    return flat


def task_of(user, week=THIS_WEEK):
    return ChoreAssignment.objects.get(assignee=user, week=week)


def test_plan_page_creates_and_shows_plan(client, planned):
    wg, anna, ben, cem = planned
    page = client.get(reverse("chores:plan", args=[wg.pk])).content.decode()
    assert ChoreAssignment.objects.filter(week=THIS_WEEK).count() == 3
    for text in ("This week", "Bad", "Küche", "Müll", "Fairness", "I'm away this week"):
        assert text in page


def test_next_week_can_be_planned_but_not_further(client, planned):
    wg, *_ = planned
    next_week = THIS_WEEK + timedelta(weeks=1)
    client.get(reverse("chores:plan", args=[wg.pk]), {"week": next_week.isoformat()})
    assert ChoreAssignment.objects.filter(week=next_week).count() == 3
    far = THIS_WEEK + timedelta(weeks=5)
    page = client.get(reverse("chores:plan", args=[wg.pk]), {"week": far.isoformat()})
    assert not ChoreAssignment.objects.filter(week=far).exists()
    assert "No plan was made" in page.content.decode()


def test_bad_week_param_falls_back_to_this_week(client, planned):
    wg, *_ = planned
    resp = client.get(reverse("chores:plan", args=[wg.pk]), {"week": "nonsense"})
    assert resp.context["week"] == THIS_WEEK


def test_done_take_skip_reopen(client, planned):
    wg, anna, ben, cem = planned
    mine = task_of(anna)
    client.post(reverse("chores:done", args=[wg.pk, mine.pk]))
    mine.refresh_from_db()
    assert mine.status == "done" and mine.done_by == anna

    client.post(reverse("chores:reopen", args=[wg.pk, mine.pk]))
    mine.refresh_from_db()
    assert mine.status == "open"

    bens = task_of(ben)
    client.post(reverse("chores:take", args=[wg.pk, bens.pk]))
    bens.refresh_from_db()
    assert bens.assignee == anna and bens.swapped_from == ben

    client.post(reverse("chores:skip", args=[wg.pk, mine.pk]))
    mine.refresh_from_db()
    assert mine.status == "skipped"


def test_skip_by_bystander_shows_error(client, planned):
    wg, anna, ben, cem = planned
    client.force_login(cem)
    bens = task_of(ben)
    resp = client.post(reverse("chores:skip", args=[wg.pk, bens.pk]), follow=True)
    assert "Only the person it" in resp.content.decode()
    bens.refresh_from_db()
    assert bens.status == "open"


def test_past_weeks_are_read_only(client, planned):
    wg, anna, *_ = planned
    old = ChoreAssignment.objects.create(
        chore=Chore.objects.first(), wg=wg, week=weeks_ago(2), assignee=anna
    )
    resp = client.post(reverse("chores:done", args=[wg.pk, old.pk]), follow=True)
    assert "Past weeks" in resp.content.decode()
    old.refresh_from_db()
    assert old.status == "open"


def test_away_toggle(client, planned):
    wg, anna, *_ = planned
    client.post(reverse("chores:away", args=[wg.pk]), {"week": THIS_WEEK.isoformat(), "away": "1"})
    assert Absence.objects.filter(user=anna, week=THIS_WEEK).exists()
    assert not ChoreAssignment.objects.filter(assignee=anna, week=THIS_WEEK).exists()
    client.post(reverse("chores:away", args=[wg.pk]), {"week": THIS_WEEK.isoformat(), "away": "0"})
    assert not Absence.objects.exists()


def test_away_in_past_shows_error(client, planned):
    wg, anna, *_ = planned
    resp = client.post(
        reverse("chores:away", args=[wg.pk]),
        {"week": weeks_ago(1).isoformat(), "away": "1"},
        follow=True,
    )
    assert "past weeks" in resp.content.decode()


def test_manage_chores(client, flat):
    wg, anna, *_ = flat
    client.force_login(anna)
    client.post(reverse("chores:manage", args=[wg.pk]), {"name": "Fenster", "frequency_weeks": "2"})
    c = Chore.objects.get(name="Fenster")
    assert c.frequency_weeks == 2
    page = client.get(reverse("chores:manage", args=[wg.pk])).content.decode()
    assert "every 2 weeks" in page
    client.post(reverse("chores:chore_toggle", args=[wg.pk, c.pk]))
    c.refresh_from_db()
    assert not c.active


def test_empty_state_links_to_manage(client, flat):
    wg, anna, *_ = flat
    client.force_login(anna)
    page = client.get(reverse("chores:plan", args=[wg.pk])).content.decode()
    assert "No chores yet" in page


@pytest.mark.parametrize("name", ["plan", "manage"])
def test_outsider_404_on_pages(client, planned, make_user, name):
    wg, *_ = planned
    client.force_login(make_user())
    assert client.get(reverse(f"chores:{name}", args=[wg.pk])).status_code == 404


@pytest.mark.parametrize("name", ["done", "take", "skip", "reopen"])
def test_other_wgs_task_via_own_url_is_404(client, planned, make_wg, name):
    wg, anna, *_ = planned
    task = task_of(anna)
    other, olga, _ = make_wg(name="Other")
    client.force_login(olga)
    assert client.post(reverse(f"chores:{name}", args=[other.pk, task.pk])).status_code == 404
    task.refresh_from_db()
    assert task.status == "open" and task.assignee == anna


def test_other_wgs_chore_toggle_is_404(client, planned, make_wg):
    wg, *_ = planned
    chore = Chore.objects.first()
    other, olga, _ = make_wg(name="Other")
    client.force_login(olga)
    assert client.post(
        reverse("chores:chore_toggle", args=[other.pk, chore.pk])
    ).status_code == 404
