from django.conf import settings
from django.db import models
from django.utils import timezone


class ReminderLog(models.Model):
    """One row per reminder mail sent. The unique constraint makes the tasks
    idempotent: a second run in the same period finds the row and sends nothing."""

    class Kind(models.TextChoices):
        PUTZPLAN = "putzplan", "Putzplan"
        DEBT = "debt", "Debt"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reminder_logs"
    )
    wg = models.ForeignKey("wgs.WG", on_delete=models.CASCADE, related_name="reminder_logs")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    period = models.CharField(max_length=10)  # ISO week, e.g. "2026-W49"
    sent_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-sent_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "wg", "kind", "period"], name="one_reminder_per_period"
            )
        ]

    def __str__(self):
        return f"{self.kind} {self.period} -> {self.user_id} ({self.wg_id})"
