"""Admin technique, en lecture : les décisions passent par l'espace entreprise (services)."""

from django.contrib import admin

from .models import AvailabilityConfirmation, ProductProposal, ProposalEvent, ProposalVariant


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ProposalVariantInline(admin.TabularInline):
    model = ProposalVariant
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ProposalEventInline(ProposalVariantInline):
    model = ProposalEvent


@admin.register(ProductProposal)
class ProductProposalAdmin(ReadOnlyAdmin):
    list_display = ["name", "supplier", "status", "updated_at"]
    list_filter = ["status"]
    search_fields = ["name", "supplier__email"]
    inlines = [ProposalVariantInline, ProposalEventInline]


@admin.register(AvailabilityConfirmation)
class AvailabilityConfirmationAdmin(ReadOnlyAdmin):
    list_display = ["product", "variant", "supplier", "status", "price_review", "requested_at", "answered_at"]
    list_filter = ["status", "price_review"]
