import json

from django.contrib import admin
from django.utils.html import format_html

from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    """Consultation seule : personne, pas même un superutilisateur, ne modifie le journal."""

    list_display = ["created_at", "action", "actor", "object_repr", "note", "ip_address"]
    list_filter = ["action", "created_at"]
    search_fields = ["object_repr", "object_id", "note", "actor__phone"]
    date_hierarchy = "created_at"
    list_select_related = ["actor"]
    fields = [
        "created_at",
        "action",
        "actor",
        "object_type",
        "object_id",
        "object_repr",
        "changes_display",
        "note",
        "ip_address",
    ]
    readonly_fields = fields

    @admin.display(description="avant / après")
    def changes_display(self, obj):
        if not obj.changes:
            return "—"
        return format_html("<pre>{}</pre>", json.dumps(obj.changes, indent=2, ensure_ascii=False))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
