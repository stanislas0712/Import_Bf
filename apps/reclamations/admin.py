"""Admin technique, en lecture : les réclamations se traitent dans l'espace entreprise."""

from django.contrib import admin

from apps.sourcing.admin import ReadOnlyAdmin

from .models import Claim


@admin.register(Claim)
class ClaimAdmin(ReadOnlyAdmin):
    list_display = ("number", "kind", "quantity", "wish", "status", "remedy", "amount_xof", "created_at")
    list_filter = ("status", "kind", "wish")
    search_fields = ("number", "order_item__order__number")
