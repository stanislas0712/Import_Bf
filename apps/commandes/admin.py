from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from apps.catalogue.formats import fcfa
from apps.comptes.confidentialite import mask_phone
from apps.paiements import services as refunds

from . import factures, remise, services
from .models import CreditNote, Invoice, Order, OrderItem, OrderStatusLog, Quotation, QuotationLine

S = Order.Status


class RefundForm(forms.Form):
    mode = forms.ChoiceField(
        label=_("Mode"),
        choices=[
            ("credit", _("Avoir sur une prochaine commande")),
            ("manual", _("Remboursement Mobile Money fait hors plateforme")),
        ],
        widget=forms.RadioSelect,
        initial="credit",
    )
    reason = forms.CharField(label=_("Motif"), max_length=200)
    proof = forms.CharField(
        label=_("Référence du remboursement Mobile Money"),
        max_length=100,
        required=False,
        help_text=_("Obligatoire pour un remboursement hors plateforme."),
    )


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
                if target == S.CANCELLED:
                    refunds.cancel_unpaid(order, by=request.user)
                else:
                    services.change_status(order, target, by=request.user)
                done += 1
            except (services.OrderError, refunds.PaymentError) as exc:
                errors.append(f"{order.number} : {exc}")
        if done:
            modeladmin.message_user(request, f"{done} commande(s) passée(s) à « {target.label} ».")
        for error in errors:
            modeladmin.message_user(request, error, messages.WARNING)

    action.__name__ = f"to_{target.value}"
    action.allowed_permissions = ("change",)
    action.short_description = _("Passer à « %(label)s »") % {"label": target.label}
    return action


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["number", "client", "status", "total_xof", "delivery_method", "created_at"]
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
        "estimated_days_max",
        "created_at",
        "updated_at",
    ]
    # « Payée » ne s'obtient que par un paiement vérifié, « Livrée » que par le code de remise.
    actions = [
        *(
            _transition_action(s)
            for s in S
            if s not in services.AUTOMATIC_STATUSES and s not in (S.DRAFT, S.PENDING_PAYMENT)
        ),
        "hand_over",
        "cancel_and_refund",
    ]

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("<int:pk>/remise/", wrap(self.handover_view), name="orders_order_remise"),
            path(
                "<int:pk>/remise/renvoyer/",
                wrap(require_POST(self.resend_code_view)),
                name="orders_order_remise_renvoyer",
            ),
        ] + super().get_urls()

    def has_hand_over_permission(self, request):
        return request.user.has_perm("orders.peut_remettre")

    def change_view(self, request, object_id, form_url="", extra_context=None):
        ready = self.has_hand_over_permission(request) and Order.objects.filter(
            pk=object_id if str(object_id).isdigit() else None, status__in=remise.HANDOVER_STATUSES
        )
        context = {"can_hand_over": bool(ready), **(extra_context or {})}
        return super().change_view(request, object_id, form_url, context)

    @admin.action(description=_("Remettre au client (code de remise)"), permissions=["hand_over"])
    def hand_over(self, request, queryset):
        if len(queryset) != 1:
            self.message_user(request, "Choisissez une seule commande à remettre.", messages.WARNING)
            return None
        return redirect("admin:orders_order_remise", queryset[0].pk)

    def _order_to_hand_over(self, request, pk):
        if not self.has_hand_over_permission(request):
            raise PermissionDenied
        return get_object_or_404(Order.objects.select_related("client").prefetch_related("items"), pk=pk)

    def handover_view(self, request, pk):
        order = self._order_to_hand_over(request, pk)
        error = None
        if request.method == "POST":
            try:
                remise.confirm(order, request.POST.get("code"), by=request.user)
            except remise.HandoverError as exc:
                error = str(exc)
            else:
                self.message_user(request, f"{order.number} : commande remise au client.", messages.SUCCESS)
                return redirect("admin:orders_order_changelist")
        elif order.status not in remise.HANDOVER_STATUSES:
            self.message_user(
                request,
                f"{order.number} : remise possible seulement une fois la commande dédouanée et prête.",
                messages.WARNING,
            )
            return redirect("admin:orders_order_changelist")
        context = {
            **self.admin_site.each_context(request),
            "title": _("Remise au client"),
            "opts": self.model._meta,
            "order": order,
            "phone": mask_phone(order.client.phone),
            "error": error,
        }
        return TemplateResponse(request, "admin/orders/order/remise.html", context)

    def resend_code_view(self, request, pk):
        order = self._order_to_hand_over(request, pk)
        try:
            remise.send_code(order, by=request.user)
        except remise.HandoverError as exc:
            self.message_user(request, f"{order.number} : {exc}", messages.ERROR)
        else:
            self.message_user(request, f"{order.number} : nouveau code envoyé par SMS.", messages.SUCCESS)
        return redirect(reverse("admin:orders_order_remise", args=[pk]))

    def has_rembourser_permission(self, request):
        return request.user.has_perm("payments.peut_rembourser")

    @admin.action(description=_("Annuler et rembourser (avoir ou Mobile Money)"), permissions=["rembourser"])
    def cancel_and_refund(self, request, queryset):
        form = RefundForm(request.POST if "apply" in request.POST else None)
        if form.is_bound and form.is_valid():
            for order in queryset:
                try:
                    amount = refunds.cancel_and_refund(
                        order,
                        by=request.user,
                        mode=form.cleaned_data["mode"],
                        reason=form.cleaned_data["reason"],
                        proof=form.cleaned_data["proof"],
                        request=request,
                    )
                except refunds.PaymentError as exc:
                    self.message_user(request, f"{order.number} : {exc}", messages.ERROR)
                else:
                    self.message_user(
                        request, f"{order.number} : annulée, {fcfa(amount)} à rendre.", messages.SUCCESS
                    )
            return None
        return TemplateResponse(
            request,
            "admin/orders/order/rembourser.html",
            {
                **self.admin_site.each_context(request),
                "title": _("Annuler et rembourser"),
                "opts": self.model._meta,
                "orders": queryset,
                "form": form,
                "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
            },
        )

    def has_add_permission(self, request):
        return False


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    """Factures émises au paiement : consultables et téléchargeables, jamais modifiées."""

    list_display = ["number", "order", "total_xof", "issued_at", "pdf_link"]
    search_fields = ["number", "order__number", "order__client__phone"]
    date_hierarchy = "issued_at"
    readonly_fields = ["number", "order", "total_xof", "issued_at", "pdf_link"]
    exclude = ["content"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("<int:pk>/pdf/", wrap(self.pdf_view), name="orders_invoice_pdf"),
        ] + super().get_urls()

    @admin.display(description=_("PDF"))
    def pdf_link(self, invoice):
        return format_html(
            '<a href="{}">Télécharger</a>', reverse("admin:orders_invoice_pdf", args=[invoice.pk])
        )

    def pdf_view(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return factures.pdf_response(get_object_or_404(Invoice, pk=pk))


@admin.register(CreditNote)
class CreditNoteAdmin(admin.ModelAdmin):
    """Factures d'avoir émises aux remboursements : consultables et téléchargeables, jamais modifiées."""

    list_display = ["number", "invoice", "amount_xof", "mode", "issued_at", "pdf_link"]
    list_filter = ["mode"]
    search_fields = ["number", "invoice__number", "invoice__order__number"]
    date_hierarchy = "issued_at"
    readonly_fields = ["number", "invoice", "amount_xof", "mode", "reason", "issued_at", "pdf_link"]
    exclude = ["content"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        wrap = self.admin_site.admin_view
        return [
            path("<int:pk>/pdf/", wrap(self.pdf_view), name="orders_creditnote_pdf"),
        ] + super().get_urls()

    @admin.display(description=_("PDF"))
    def pdf_link(self, note):
        return format_html(
            '<a href="{}">Télécharger</a>', reverse("admin:orders_creditnote_pdf", args=[note.pk])
        )

    def pdf_view(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        return factures.credit_note_response(get_object_or_404(CreditNote, pk=pk))


class QuotationLineInline(admin.TabularInline):
    model = QuotationLine
    extra = 0
    can_delete = False
    fields = ["product_name", "variant_label", "quantity", "unit_price_xof"]
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Quotation)
class QuotationAdmin(admin.ModelAdmin):
    """Lecture seule : un devis s'envoie et s'annule depuis l'espace entreprise (journalisé)."""

    list_display = ["number", "client", "status", "total_xof", "expires_at", "created_at"]
    list_filter = ["status"]
    search_fields = ["number", "client__phone", "client__last_name"]
    inlines = [QuotationLineInline]

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
