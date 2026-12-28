"""Admin technique, en lecture : les décisions passent par l'espace entreprise (services)."""

from django.contrib import admin

from apps.sourcing.admin import ReadOnlyAdmin

from .models import Delivery, DeliveryItem, Parcel, ParcelItem, Shipment, ShipmentEvent


class ParcelItemInline(admin.TabularInline):
    model = ParcelItem
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ShipmentEventInline(ParcelItemInline):
    model = ShipmentEvent


class DeliveryItemInline(ParcelItemInline):
    model = DeliveryItem


@admin.register(Shipment)
class ShipmentAdmin(ReadOnlyAdmin):
    list_display = ["number", "mode", "status", "shipped_at", "received_at"]
    list_filter = ["status", "mode"]
    search_fields = ["number", "tracking"]
    inlines = [ShipmentEventInline]


@admin.register(Parcel)
class ParcelAdmin(ReadOnlyAdmin):
    list_display = ["number", "supplier", "shipment", "status", "weight_kg"]
    list_filter = ["status"]
    search_fields = ["number"]
    inlines = [ParcelItemInline]


@admin.register(Delivery)
class DeliveryAdmin(ReadOnlyAdmin):
    list_display = ["number", "order", "status", "delivered_at"]
    list_filter = ["status"]
    search_fields = ["number", "order__number"]
    exclude = ["code_hash"]  # jamais affiché, même haché
    inlines = [DeliveryItemInline]
