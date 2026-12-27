from django.contrib import admin
from django.utils.html import format_html

from .models import BackupRun


@admin.register(BackupRun)
class BackupRunAdmin(admin.ModelAdmin):
    """Historique en lecture seule : les sauvegardes se lancent par Celery ou en ligne de commande."""

    list_display = ["started_at", "kind", "status_badge", "name", "size", "duration"]
    list_filter = ["kind", "status"]
    date_hierarchy = "started_at"
    readonly_fields = [f.name for f in BackupRun._meta.fields]

    @admin.display(description="statut", ordering="status")
    def status_badge(self, obj):
        colors = {"success": "#1a7f37", "failed": "#cf222e", "running": "#9a6700"}
        return format_html('<b style="color:{}">{}</b>', colors[obj.status], obj.get_status_display())

    @admin.display(description="taille", ordering="size_bytes")
    def size(self, obj):
        if obj.size_bytes is None:
            return "—"
        return (
            f"{obj.size_bytes / 1024 / 1024:.1f} Mo"
            if obj.size_bytes >= 1024 * 1024
            else f"{obj.size_bytes / 1024:.0f} Ko"
        )

    @admin.display(description="durée")
    def duration(self, obj):
        return f"{obj.duration.total_seconds():.0f} s" if obj.duration else "—"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
