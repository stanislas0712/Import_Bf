"""Admin technique, en lecture : les décisions passent par l'espace entreprise (services)."""

from django.contrib import admin

from apps.commandes.models import SalesBatch
from apps.sourcing.admin import ReadOnlyAdmin

from .models import MissionEvent, MissionLine, PurchaseMission, PurchaseProof, StockoutCase


class LineInline(admin.TabularInline):
    model = MissionLine
    extra = 0
    can_delete = False
    exclude = ["product", "variant"]

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class EventInline(LineInline):
    model = MissionEvent
    exclude = []


class ProofInline(LineInline):
    model = PurchaseProof
    exclude = ["file"]  # servies seulement par les vues qui vérifient les droits


@admin.register(PurchaseMission)
class PurchaseMissionAdmin(ReadOnlyAdmin):
    list_display = ["number", "supplier", "status", "deadline", "created_at"]
    list_filter = ["status"]
    search_fields = ["number", "supplier__email"]
    inlines = [LineInline, ProofInline, EventInline]


@admin.register(StockoutCase)
class StockoutCaseAdmin(ReadOnlyAdmin):
    list_display = ["order_item", "quantity", "status", "created_at"]
    list_filter = ["status"]


@admin.register(SalesBatch)
class SalesBatchAdmin(ReadOnlyAdmin):
    list_display = ["name", "status", "closes_at", "closed_at"]
    list_filter = ["status"]
