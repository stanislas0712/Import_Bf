"""Admin technique, en lecture : les dépenses se saisissent et se répartissent dans l'espace entreprise."""

from django.contrib import admin

from apps.sourcing.admin import ReadOnlyAdmin

from .models import Expense, ExpenseAllocation, LotClosure


class AllocationInline(admin.TabularInline):
    model = ExpenseAllocation
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Expense)
class ExpenseAdmin(ReadOnlyAdmin):
    list_display = ("number", "label", "kind", "amount_xof", "paid_on", "mission", "shipment", "allocated_at")
    list_filter = ("kind", "key")
    search_fields = ("number", "label")
    exclude = ("proof",)
    inlines = [AllocationInline]


@admin.register(LotClosure)
class LotClosureAdmin(ReadOnlyAdmin):
    list_display = ("mission", "shipment", "closed_by", "closed_at")
