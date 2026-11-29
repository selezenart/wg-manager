from django.contrib import admin

from .models import Expense, ExpenseRevision, ExpenseShare, RecurringExpense, Settlement
from .money import format_euro


class ExpenseShareInline(admin.TabularInline):
    model = ExpenseShare
    extra = 0
    fields = ["user", "amount_cents", "weight"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class ExpenseRevisionInline(admin.TabularInline):
    model = ExpenseRevision
    extra = 0
    fields = ["created_at", "action", "actor", "data"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    """Read-mostly: edits go through the app so shares and history stay correct."""

    list_display = ["description", "wg", "payer", "amount", "date", "split_type", "is_live"]
    list_filter = ["wg", "split_type", ("deleted_at", admin.EmptyFieldListFilter)]
    search_fields = ["description", "payer__name", "wg__name"]
    date_hierarchy = "date"
    list_select_related = ["wg", "payer"]
    readonly_fields = [
        "wg", "payer", "amount_cents", "split_type", "created_by", "created_at",
        "updated_at", "deleted_at", "deleted_by",
    ]
    fields = ["description", "date", "receipt", *readonly_fields]
    inlines = [ExpenseShareInline, ExpenseRevisionInline]

    @admin.display(description="Amount", ordering="amount_cents")
    def amount(self, obj):
        return format_euro(obj.amount_cents)

    @admin.display(description="Live", boolean=True)
    def is_live(self, obj):
        return obj.deleted_at is None

    def has_add_permission(self, request):
        return False


@admin.register(ExpenseRevision)
class ExpenseRevisionAdmin(admin.ModelAdmin):
    list_display = ["expense", "action", "actor", "created_at"]
    list_filter = ["action"]
    readonly_fields = ["expense", "action", "actor", "created_at", "data"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Settlement)
class SettlementAdmin(admin.ModelAdmin):
    list_display = ["wg", "from_user", "to_user", "amount", "paid_at", "created_by", "is_live"]
    list_filter = ["wg", ("deleted_at", admin.EmptyFieldListFilter)]
    list_select_related = ["wg", "from_user", "to_user", "created_by"]
    readonly_fields = [
        "wg", "from_user", "to_user", "amount_cents", "paid_at", "created_by",
        "deleted_at", "deleted_by",
    ]

    @admin.display(description="Amount", ordering="amount_cents")
    def amount(self, obj):
        return format_euro(obj.amount_cents)

    @admin.display(description="Live", boolean=True)
    def is_live(self, obj):
        return obj.deleted_at is None

    def has_add_permission(self, request):
        return False


@admin.register(RecurringExpense)
class RecurringExpenseAdmin(admin.ModelAdmin):
    list_display = ["description", "wg", "payer", "amount", "day_of_month", "active", "last_error"]
    list_filter = ["active", "wg"]
    list_select_related = ["wg", "payer"]
    readonly_fields = ["wg", "payer", "split_type", "split", "created_by", "created_at"]

    @admin.display(description="Amount", ordering="amount_cents")
    def amount(self, obj):
        return format_euro(obj.amount_cents)
