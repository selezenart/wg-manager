from datetime import timedelta

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from wgs.models import WG


def week_start(day=None):
    """The Monday of the week `day` falls in (today by default)."""
    day = day or timezone.localdate()
    return day - timedelta(days=day.weekday())


class Chore(models.Model):
    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="chores")
    name = models.CharField(_("name"), max_length=80)
    frequency_weeks = models.PositiveSmallIntegerField(
        _("every … weeks"),
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(4)],
    )
    # The first week the chore is due; with frequency 2 it repeats every other week from here.
    start_week = models.DateField(default=week_start)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def is_due(self, week):
        if not self.active or week < self.start_week:
            return False
        return ((week - self.start_week).days // 7) % self.frequency_weeks == 0


class ChoreAssignment(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", _("open")
        DONE = "done", _("done")
        SKIPPED = "skipped", _("skipped")

    chore = models.ForeignKey(Chore, on_delete=models.CASCADE, related_name="assignments")
    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="chore_assignments")
    week = models.DateField()  # always a Monday
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="chore_assignments"
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    # Who the task was planned for before someone else took it over.
    swapped_from = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    done_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    done_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["week", "chore__name"]
        constraints = [
            # Planning a week twice (two page loads at once) can't double-book a chore.
            models.UniqueConstraint(fields=["chore", "week"], name="one_assignment_per_chore_week")
        ]
        indexes = [models.Index(fields=["wg", "week"])]

    def __str__(self):
        return f"{self.chore} · {self.week} · {self.assignee}"


class Absence(models.Model):
    """'I'm away this week': no tasks, and no share of that week's tasks owed."""

    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="absences")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="absences"
    )
    week = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["wg", "user", "week"], name="one_absence_per_week")
        ]

    def __str__(self):
        return f"{self.user} away {self.week}"
