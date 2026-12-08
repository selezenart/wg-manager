"""Reminder e-mails. Each mail is logged in `ReminderLog` in the same transaction
as the send: if sending raises, the log row rolls back and the next run retries."""

import logging
from datetime import datetime, time, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import EmailMessage
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from chores.models import Absence, ChoreAssignment, week_start
from chores.services import ensure_week
from demo.services import is_demo_user
from expenses.balances import balance_map
from expenses.models import ExpenseShare, Settlement
from expenses.money import format_euro
from expenses.services import suggested_transfers
from wgs.models import WG

from .models import ReminderLog

logger = logging.getLogger(__name__)

DEBT_AGE_DAYS = 14


def _period(day):
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _empty():
    return {"sent": 0, "skipped": 0, "failed": 0}


def _link(name, wg):
    return settings.SITE_URL.rstrip("/") + reverse(name, args=[wg.pk])


def _deliver(*, user, wg, kind, period, subject, template, context):
    """Send one mail and log it atomically. Returns 'sent', 'skipped' or 'failed'."""
    if is_demo_user(user):
        return "skipped"  # the shared demo accounts never get mail
    if ReminderLog.objects.filter(user=user, wg=wg, kind=kind, period=period).exists():
        return "skipped"
    try:
        # The log row rolls back if sending raises, so the next run retries. A commit
        # failure after a successful send could resend once; fine for reminders.
        with transaction.atomic():
            ReminderLog.objects.create(user=user, wg=wg, kind=kind, period=period)
            with translation.override(user.language or settings.LANGUAGE_CODE):
                body = render_to_string(template, {"user": user, "wg": wg, **context(user)})
                message = EmailMessage(
                    subject=subject(wg),
                    body=body.strip() + "\n",
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    to=[user.email],
                )
                message.send()
    except IntegrityError:
        return "skipped"  # a parallel run logged it first
    except Exception:
        logger.exception("Could not send %s reminder to user %s", kind, user.pk)
        return "failed"
    return "sent"


# --- Putzplan ------------------------------------------------------------------


def send_putzplan_reminders(today=None):
    today = today or timezone.localdate()
    week = week_start(today)
    period = _period(week)
    result = _empty()
    for wg in WG.objects.filter(chores__active=True).distinct():
        ensure_week(wg, week)
        away = set(Absence.objects.filter(wg=wg, week=week).values_list("user_id", flat=True))
        members = wg.memberships.active().select_related("user")
        open_tasks = ChoreAssignment.objects.filter(
            wg=wg, week=week, status=ChoreAssignment.Status.OPEN
        ).select_related("chore")
        by_user = {}
        for assignment in open_tasks:
            by_user.setdefault(assignment.assignee_id, []).append(assignment)
        for membership in members:
            user = membership.user
            tasks = by_user.get(user.pk)
            if not tasks or user.pk in away or not user.is_active:
                continue
            outcome = _deliver(
                user=user,
                wg=wg,
                kind=ReminderLog.Kind.PUTZPLAN,
                period=period,
                subject=lambda wg: _("Putzplan this week in %(wg)s") % {"wg": wg.name},
                template="reminders/putzplan.txt",
                context=lambda u, tasks=tasks, wg=wg: {
                    "assignments": tasks,
                    "url": _link("chores:plan", wg),
                },
            )
            result[outcome] += 1
    return result


# --- debts ---------------------------------------------------------------------


def _has_old_share(wg, user_id, cutoff_date):
    return ExpenseShare.objects.filter(
        expense__wg=wg,
        expense__deleted_at__isnull=True,
        expense__date__lte=cutoff_date,
        user_id=user_id,
    ).exists()


def _settled_recently(wg, user_id, start, end):
    """A live settlement by the user between the two aware datetimes."""
    recent = Settlement.objects.live().filter(
        wg=wg, from_user_id=user_id, paid_at__gte=start, paid_at__lt=end
    )
    return recent.exists()


def send_debt_reminders(today=None):
    today = today or timezone.localdate()
    period = _period(today)
    cutoff_date = today - timedelta(days=DEBT_AGE_DAYS)
    # One clock: the same local-date window as the share rule, [today - 14 days, today].
    start = timezone.make_aware(datetime.combine(cutoff_date, time.min))
    end = timezone.make_aware(datetime.combine(today + timedelta(days=1), time.min))
    result = _empty()
    for wg in WG.objects.all():
        debtors = {uid: c for uid, c in balance_map(wg).items() if c < 0}
        if not debtors:
            continue
        users = get_user_model().objects.filter(pk__in=debtors, is_active=True)
        transfers = None
        for user in users:
            if not _has_old_share(wg, user.pk, cutoff_date):
                continue
            if _settled_recently(wg, user.pk, start, end):
                continue
            if transfers is None:
                transfers = suggested_transfers(wg)

            def context(u, owed=-debtors[user.pk], mine=transfers, wg=wg):
                return {
                    "amount": format_euro(owed),
                    "transfers": [
                        {"to_user": t["to_user"], "amount": format_euro(t["cents"])}
                        for t in mine
                        if t["from_user"].pk == u.pk
                    ],
                    "url": _link("expenses:settle", wg),
                }

            outcome = _deliver(
                user=user,
                wg=wg,
                kind=ReminderLog.Kind.DEBT,
                period=period,
                subject=lambda wg: _("You still owe money in %(wg)s") % {"wg": wg.name},
                template="reminders/debt.txt",
                context=context,
            )
            result[outcome] += 1
    return result
