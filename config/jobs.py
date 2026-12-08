"""Scheduled jobs as plain HTTP endpoints, for Vercel Schedules.

On Vercel there is no Celery worker; Vercel Schedules POSTs to these URLs on
the cadence in vercel.json and sends `Authorization: Bearer <CRON_SECRET>`.
In Docker, Celery beat runs the same service functions (config/celery.py), so
both setups share one implementation. Every job is idempotent, so a repeated
or overlapping run does no harm.
"""

import hmac
import logging

from django.conf import settings
from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from demo.services import reset_demo
from expenses.services import run_recurring_expenses
from reminders.services import send_debt_reminders, send_putzplan_reminders

logger = logging.getLogger(__name__)

JOBS = {
    "recurring-expenses": run_recurring_expenses,
    "putzplan-reminders": send_putzplan_reminders,
    "debt-reminders": send_debt_reminders,
    "reset-demo": reset_demo,
}


def _authorized(request):
    secret = settings.CRON_SECRET
    if not secret:
        return False
    sent = request.headers.get("Authorization", "")
    return hmac.compare_digest(sent.encode(), f"Bearer {secret}".encode())


@csrf_exempt
@never_cache
@require_POST
def run_job(request, name):
    job = JOBS.get(name)
    # Unknown job, no secret configured or a wrong one: all look the same.
    if job is None or not _authorized(request):
        raise Http404
    result = job()
    logger.info("job %s: %s", name, result)
    return JsonResponse({"job": name, "result": result})
