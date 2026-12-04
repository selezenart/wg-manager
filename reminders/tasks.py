"""Reminder e-mails, run by Celery beat (schedule in config/celery.py).

Both tasks take no arguments, are idempotent within their period, and return a
dict of counts: {"sent": 2, "skipped": 1, "failed": 0}.
"""

from celery import shared_task

from . import services


@shared_task
def send_putzplan_reminders():
    return services.send_putzplan_reminders()


@shared_task
def send_debt_reminders():
    return services.send_debt_reminders()
