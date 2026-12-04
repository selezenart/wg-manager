"""Reminder e-mails, run by Celery beat (schedule in config/celery.py).

Contract (week 5): both tasks take no arguments, are idempotent within their
period, and return a dict of counts, e.g. {"sent": 2, "skipped": 1}.
"""

from celery import shared_task


@shared_task
def send_putzplan_reminders():
    raise NotImplementedError


@shared_task
def send_debt_reminders():
    raise NotImplementedError
