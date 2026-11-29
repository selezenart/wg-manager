import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class WG(models.Model):
    name = models.CharField(_("name"), max_length=100)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_wgs",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "WG"
        verbose_name_plural = "WGs"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("wgs:detail", args=[self.pk])

    def active_memberships(self):
        return self.memberships.active().select_related("user")


class MembershipQuerySet(models.QuerySet):
    def active(self):
        return self.filter(left_at__isnull=True)


class Membership(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", _("Admin")
        MEMBER = "member", _("Member")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships"
    )
    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.MEMBER)
    joined_at = models.DateTimeField(default=timezone.now)
    # Kept instead of deleting the row, so past expenses still point at a member.
    left_at = models.DateTimeField(null=True, blank=True)

    objects = MembershipQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "wg"],
                condition=Q(left_at__isnull=True),
                name="one_active_membership_per_user_and_wg",
            )
        ]
        ordering = ["joined_at"]

    def __str__(self):
        return f"{self.user} in {self.wg} ({self.role})"

    @property
    def is_active(self):
        return self.left_at is None

    @property
    def is_admin(self):
        return self.role == self.Role.ADMIN


def _new_token():
    return secrets.token_urlsafe(24)


def _default_expiry():
    return timezone.now() + timedelta(days=settings.INVITE_TTL_DAYS)


class Invite(models.Model):
    """A reusable join link for one WG. Creating a new one revokes older ones."""

    wg = models.ForeignKey(WG, on_delete=models.CASCADE, related_name="invites")
    token = models.CharField(max_length=64, unique=True, default=_new_token)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(default=_default_expiry)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Invite to {self.wg}"

    def get_absolute_url(self):
        return reverse("wgs:join", args=[self.token])

    @property
    def is_valid(self):
        return timezone.now() < self.expires_at
