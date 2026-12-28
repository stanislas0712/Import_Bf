import json
import secrets

from django import forms
from django.contrib import admin, messages
from django.utils import timezone
from django.utils.html import format_html

from apps.journal import services as journal

from . import operations
from .models import Credit, LedgerEntry, ManualOperation, Payment, PaymentAlert
from .services import PaymentError


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    """Consultation seule : un paiement ne change que par l'agrégateur ou par les services."""

    list_display = [
        "reference",
        "order",
        "kind",
        "amount_xof",
        "confirmed_amount_xof",
        "operator",
        "status",
        "credited",
        "created_at",
        "paid_at",
    ]
    list_filter = ["status", "kind", "operator", "provider", "credited", "created_at"]
    search_fields = ["reference", "provider_reference", "order__number"]
    date_hierarchy = "created_at"
    list_select_related = ["order"]
    exclude = ["raw_response"]
    readonly_fields = [
        "reference",
        "order",
        "kind",
        "amount_xof",
        "confirmed_amount_xof",
        "currency",
        "operator",
        "provider",
        "provider_reference",
        "status",
        "credited",
        "check_count",
        "failure_reason",
        "raw_display",
        "created_by",
        "created_at",
        "updated_at",
        "paid_at",
    ]

    @admin.display(description="réponse de l’agrégateur")
    def raw_display(self, obj):
        if not obj.raw_response:
            return "—"
        return format_html("<pre>{}</pre>", json.dumps(obj.raw_response, indent=2, ensure_ascii=False))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Credit)
class CreditAdmin(admin.ModelAdmin):
    list_display = ["created_at", "client", "amount_xof", "step", "reason", "order", "created_by"]
    list_filter = ["step", "created_at"]
    search_fields = ["client__phone", "order__number", "reason"]
    list_select_related = ["client", "order", "created_by"]
    readonly_fields = [
        "client",
        "amount_xof",
        "step",
        "reason",
        "order",
        "payment",
        "created_by",
        "created_at",
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReadOnlyAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LedgerEntry)
class LedgerEntryAdmin(ReadOnlyAdmin):
    """Écritures comptables : consultation seule, elles ne se corrigent que par une écriture inverse."""

    list_display = ["created_at", "order", "kind", "step", "amount_xof", "payment", "note", "created_by"]
    list_filter = ["kind", "step", "created_at"]
    search_fields = ["order__number", "payment__reference", "note"]
    date_hierarchy = "created_at"
    list_select_related = ["order", "payment", "created_by"]
    readonly_fields = list_display


@admin.register(PaymentAlert)
class PaymentAlertAdmin(ReadOnlyAdmin):
    list_display = ["created_at", "kind", "message", "payment", "resolved_at", "resolved_by"]
    list_filter = ["kind", ("resolved_at", admin.EmptyFieldListFilter), "created_at"]
    search_fields = ["message", "payment__reference", "payment__order__number"]
    list_select_related = ["payment", "resolved_by"]
    readonly_fields = list_display
    actions = ["resolve"]

    def has_change_permission(self, request, obj=None):
        # Nécessaire pour l'action « Marquer comme traitée » ; les champs restent en lecture seule.
        return request.user.has_perm("payments.change_paymentalert")

    @admin.action(description="Marquer comme traitée")
    def resolve(self, request, queryset):
        for alert in queryset.filter(resolved_at__isnull=True):
            alert.resolved_at = timezone.now()
            alert.resolved_by = request.user
            alert.save(update_fields=["resolved_at", "resolved_by"])
            journal.record(
                journal.Action.PAYMENT, actor=request.user, obj=alert, note="Alerte traitée", request=request
            )


class ManualOperationForm(forms.ModelForm):
    """La demande passe par les services : plafond, droits, double validation."""

    cle = forms.CharField(widget=forms.HiddenInput)

    class Meta:
        model = ManualOperation
        fields = ["order", "kind", "mode", "amount_xof", "reason", "proof"]
        help_texts = {
            "mode": "Pour un remboursement seulement.",
            "proof": "Référence Mobile Money ou numéro de reçu : obligatoire sauf avoir.",
        }

    request = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cle"].initial = secrets.token_urlsafe(16)

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        common = {
            "amount": data["amount_xof"],
            "reason": data["reason"],
            "proof": data.get("proof", ""),
            "by": self.request.user,
            "key": data["cle"],
            "request": self.request,
        }
        try:
            if data["kind"] == ManualOperation.Kind.REFUND:
                self.instance = operations.request_refund(data["order"], mode=data.get("mode"), **common)
            else:
                self.instance = operations.request_cash(data["order"], **common)
        except PaymentError as exc:
            raise forms.ValidationError(str(exc)) from exc
        return data


@admin.register(ManualOperation)
class ManualOperationAdmin(admin.ModelAdmin):
    form = ManualOperationForm
    list_display = [
        "created_at",
        "order",
        "kind",
        "mode",
        "amount_xof",
        "status",
        "requested_by",
        "decided_by",
    ]
    list_filter = ["status", "kind", "mode", "created_at"]
    search_fields = ["order__number", "proof", "reason"]
    list_select_related = ["order", "requested_by", "decided_by"]
    raw_id_fields = ["order"]
    actions = ["approve", "reject"]

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return []
        return [*self.list_display, "step", "reason", "proof", "payment", "decided_at", "key"]

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        return type(form.__name__, (form,), {"request": request})

    def has_add_permission(self, request):
        return request.user.has_perm(operations.PERMISSION)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_rembourser_permission(self, request):
        return request.user.has_perm(operations.PERMISSION)

    def save_model(self, request, obj, form, change):
        pass  # déjà enregistrée par le service ; une autre personne la valide (RG-ACC-04)

    def _decide(self, request, queryset, decide, done):
        for op in queryset:
            try:
                decide(op, by=request.user, request=request)
            except PaymentError as exc:
                self.message_user(request, f"{op} : {exc}", messages.ERROR)
            else:
                self.message_user(request, f"{op} : {done}.", messages.SUCCESS)

    def has_valider_permission(self, request):
        return request.user.has_perm(operations.VALIDATION)

    @admin.action(description="Valider (seconde personne)", permissions=["valider"])
    def approve(self, request, queryset):
        self._decide(request, queryset, operations.approve, "validée et exécutée")

    @admin.action(description="Rejeter", permissions=["valider"])
    def reject(self, request, queryset):
        def reject(op, *, by, request=None):
            return operations.reject(
                op, by=by, reason="Rejetée depuis l’administration technique", request=request
            )

        self._decide(request, queryset, reject, "rejetée")
