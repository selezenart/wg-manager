from django.contrib import admin

from .models import Absence, Chore, ChoreAssignment


@admin.register(Chore)
class ChoreAdmin(admin.ModelAdmin):
    list_display = ["name", "wg", "frequency_weeks", "start_week", "active"]
    list_filter = ["active", "wg"]


@admin.register(ChoreAssignment)
class ChoreAssignmentAdmin(admin.ModelAdmin):
    list_display = ["week", "chore", "wg", "assignee", "status", "swapped_from", "done_by"]
    list_filter = ["status", "wg", "week"]
    list_select_related = ["chore", "wg", "assignee", "swapped_from", "done_by"]
    date_hierarchy = "week"


@admin.register(Absence)
class AbsenceAdmin(admin.ModelAdmin):
    list_display = ["user", "wg", "week"]
    list_filter = ["wg"]
