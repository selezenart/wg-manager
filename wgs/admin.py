from django.contrib import admin

from .models import WG, Invite, Membership


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    fields = ["user", "role", "joined_at", "left_at"]
    autocomplete_fields = ["user"]


@admin.register(WG)
class WGAdmin(admin.ModelAdmin):
    list_display = ["name", "created_by", "created_at", "member_count"]
    search_fields = ["name"]
    inlines = [MembershipInline]

    @admin.display(description="Active members")
    def member_count(self, obj):
        return obj.memberships.active().count()


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "wg", "role", "joined_at", "left_at"]
    list_filter = ["role", "wg"]
    search_fields = ["user__email", "user__name", "wg__name"]


@admin.register(Invite)
class InviteAdmin(admin.ModelAdmin):
    list_display = ["wg", "created_by", "created_at", "expires_at"]
    readonly_fields = ["token"]
