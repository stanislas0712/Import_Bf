from django.contrib import admin
from django.forms.models import model_to_dict

from .models import ExchangeRate, FreightRate, PricingSettings


class VersionedSettingAdmin(admin.ModelAdmin):
    """Ajout seulement : une modification = une nouvelle version, l'historique reste intact."""

    readonly_fields = ["created_at", "created_by"]

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_changeform_initial_data(self, request):
        """Pré-remplit le formulaire avec la version en vigueur."""
        initial = super().get_changeform_initial_data(request)
        filters = {"mode": request.GET["mode"]} if "mode" in request.GET else {}
        current = self.model.current(**filters)
        if current is not None:
            exclude = {"id", "created_at", "created_by", "note"}
            initial = {**{k: v for k, v in model_to_dict(current).items() if k not in exclude}, **initial}
        return initial

    def save_model(self, request, obj, form, change):
        obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(ExchangeRate)
class ExchangeRateAdmin(VersionedSettingAdmin):
    list_display = ["created_at", "cny_to_xof", "source", "created_by", "note"]


@admin.register(FreightRate)
class FreightRateAdmin(VersionedSettingAdmin):
    list_display = [
        "created_at",
        "mode",
        "price_per_kg_xof",
        "price_per_cbm_xof",
        "transit_days_min",
        "transit_days_max",
        "created_by",
    ]
    list_filter = ["mode"]


@admin.register(PricingSettings)
class PricingSettingsAdmin(VersionedSettingAdmin):
    list_display = [
        "created_at",
        "supplier_commission",
        "transfer_fee",
        "customs_rate",
        "margin_rate",
        "default_freight_mode",
        "created_by",
    ]
