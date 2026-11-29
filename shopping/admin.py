from django.contrib import admin

from .models import ShoppingItem


@admin.register(ShoppingItem)
class ShoppingItemAdmin(admin.ModelAdmin):
    list_display = ["name", "quantity", "wg", "added_by", "bought_by", "bought_at", "expense"]
    list_filter = ["wg", ("bought_at", admin.EmptyFieldListFilter)]
    list_select_related = ["wg", "added_by", "bought_by", "expense"]
    search_fields = ["name"]
