"""Celery app. Start a worker with `celery -A config worker` and the scheduler
with `celery -A config beat`."""

import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("wg_manager")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

app.conf.beat_schedule = {
    # Daily, so a missed run (server down on the due day) catches up the next day.
    "create-recurring-expenses": {
        "task": "expenses.tasks.create_recurring_expenses",
        "schedule": crontab(hour=6, minute=0),
    },
    # Monday morning: everyone's tasks for the week.
    "putzplan-reminders": {
        "task": "reminders.tasks.send_putzplan_reminders",
        "schedule": crontab(day_of_week="mon", hour=8, minute=0),
    },
    # Daily; the task itself sends each person at most one debt reminder a week.
    "debt-reminders": {
        "task": "reminders.tasks.send_debt_reminders",
        "schedule": crontab(hour=18, minute=0),
    },
}
