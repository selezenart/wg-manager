from celery import shared_task

from . import services


@shared_task
def create_recurring_expenses():
    """Runs daily from Celery beat. Idempotent: see services.run_recurring_expenses."""
    return services.run_recurring_expenses()
