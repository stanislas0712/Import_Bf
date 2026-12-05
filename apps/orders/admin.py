from django.contrib import admin, messages
from django.utils.translation import gettext_lazy as _

from . import services
from .models import Order, OrderItem, OrderStatusLog

S = Order.Status


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    fields = ["product", "variant", "product_name", "variant_label", "unit_price_xof", "quantity"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class OrderStatusLogInline(admin.TabularInline):
    model = OrderStatusLog
    extra = 0
    fields = ["created_at", "from_status", "to_status", "changed_by", "note"]
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


def _transition_action(target):
    def action(modeladmin, request, queryset):
        done, errors = 0, []
        for order in queryset:
            try:
                services.change_status(order, target, by=request.user)
                done += 1
            except services.OrderError as exc:
                errors.append(f"{order.number} : {exc}")
        if done:
            modeladmin.message_user(request, f"{done} commande(s) passée(s) à « {target.label} ».")
        for error in errors:
            modeladmin.message_user(request, error, messages.WARNING)

    action.__name__ = f"to_{target.value}"
    action.short_description = _("Passer à « %(label)s »") % {"label": target.label}
    return action


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["number", "client", "status", "total_xof", "deposit_xof", "delivery_method", "created_at"]
    list_filter = ["status", "delivery_method", "created_at"]
    search_fields = ["number", "client__phone", "contact_name", "contact_phone"]
    date_hierarchy = "created_at"
    inlines = [OrderItemInline, OrderStatusLogInline]
    readonly_fields = [
        "number",
        "client",
        "status",
        "subtotal_xof",
        "delivery_fee_xof",
        "total_xof",
        "deposit_xof",
        "estimated_days_max",
        "created_at",
        "updated_at",
    ]
    actions = [_transition_action(s) for s in S if s != S.PENDING_DEPOSIT]

    def has_add_permission(self, request):
        return False
