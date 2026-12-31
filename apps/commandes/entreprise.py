"""Espace entreprise : commandes, leurs factures et les alertes de paiement.

L'administration Django est réservée à l'administrateur ; l'équipe suit et traite les commandes
ici, avec les mêmes services et les mêmes droits : voir `orders.view_order`, changer le statut
`orders.change_order`, annuler et rembourser `payments.peut_rembourser`, montants payés
`payments.view_payment`, alertes `payments.view_paymentalert` et `payments.change_paymentalert`.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalogue.formats import fcfa
from apps.comptes.acces import company_required
from apps.journal import services as journal
from apps.paiements import services as refunds
from apps.paiements.models import PaymentAlert

from . import factures, services
from .forms_entreprise import RefundForm
from .models import CreditNote, Invoice, Order

PAGE_SIZE = 30
S = Order.Status


def manual_statuses(order) -> list:
    """Statuts qu'une personne peut donner à cette commande : ni ceux qui suivent un paiement, une
    mission ou une remise, ni le remboursement, qui a son propre formulaire."""
    allowed = services.ALLOWED_TRANSITIONS.get(order.status, set()) - services.AUTOMATIC_STATUSES
    return [s for s in S if s in allowed and s not in (S.DRAFT, S.PENDING_PAYMENT, S.REFUNDING)]


@company_required("orders.view_order")
def orders(request):
    wanted = [s for s in request.GET.get("statut", "").split(",") if s in S.values]
    queryset = Order.objects.select_related("client").order_by("-created_at")
    if wanted:
        queryset = queryset.filter(status__in=wanted)
    q = request.GET.get("q", "").strip()
    if q:
        queryset = queryset.filter(
            Q(number__icontains=q)
            | Q(contact_name__icontains=q)
            | Q(contact_phone__icontains=q)
            | Q(client__last_name__icontains=q)
            | Q(client__phone__icontains=q)
        )
    alerts = None
    if request.user.has_perm("payments.view_paymentalert"):
        alerts = PaymentAlert.objects.filter(resolved_at__isnull=True).select_related("payment__order")
    return render(
        request,
        "entreprise/commandes.html",
        {
            "page": Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page")),
            "status": wanted[0] if len(wanted) == 1 else "",
            "several": ",".join(wanted) if len(wanted) > 1 else "",
            "several_labels": ", ".join(str(S(s).label) for s in wanted),
            "statuses": S.choices,
            "q": q,
            "alerts": alerts,
        },
    )


@company_required("orders.view_order")
def order_detail(request, number):
    order = get_object_or_404(Order.objects.select_related("client", "delivery_zone"), number=number)
    user = request.user
    invoice = Invoice.objects.filter(order=order).first() if user.has_perm("orders.view_invoice") else None
    can_refund = user.has_perm("payments.peut_rembourser") and S.REFUNDING in (
        services.ALLOWED_TRANSITIONS.get(order.status, set())
    )
    return render(
        request,
        "entreprise/commande.html",
        {
            "order": order,
            "items": order.items.select_related("product"),
            "logs": order.status_logs.select_related("changed_by").order_by("-created_at", "-pk"),
            "payments": order.payments.order_by("-created_at")
            if user.has_perm("payments.view_payment")
            else None,
            "invoice": invoice,
            "credit_notes": (
                invoice.credit_notes.all() if invoice and user.has_perm("orders.view_creditnote") else []
            ),
            "statuses": manual_statuses(order) if user.has_perm("orders.change_order") else [],
            "refund_form": RefundForm() if can_refund else None,
        },
    )


@require_POST
@company_required("orders.view_order")
def order_action(request, number):
    order = get_object_or_404(Order, number=number)
    action = request.POST.get("action")
    try:
        if action == "statut":
            if not request.user.has_perm("orders.change_order"):
                raise PermissionDenied
            target = request.POST.get("statut")
            if target not in manual_statuses(order):
                raise services.OrderError("Ce changement de statut n'est pas possible.")
            if target == S.CANCELLED:
                refunds.cancel_unpaid(order, by=request.user)
            else:
                services.change_status(order, S(target), by=request.user)
            messages.success(request, f"Commande passée à « {S(target).label} ».")
        elif action == "rembourser":
            if not request.user.has_perm("payments.peut_rembourser"):
                raise PermissionDenied
            form = RefundForm(request.POST)
            if not form.is_valid():
                raise refunds.PaymentError("Indiquez le mode et le motif du remboursement.")
            amount = refunds.cancel_and_refund(
                order,
                by=request.user,
                mode=form.cleaned_data["mode"],
                reason=form.cleaned_data["reason"],
                proof=form.cleaned_data["proof"],
                request=request,
            )
            messages.success(request, f"Commande annulée, {fcfa(amount)} à rendre.")
        else:
            messages.error(request, "Action inconnue.")
    except (services.OrderError, refunds.PaymentError) as exc:
        messages.error(request, str(exc))
    return redirect("company:order", number=order.number)


@company_required("orders.view_invoice")
def invoice_pdf(request, number):
    return factures.pdf_response(get_object_or_404(Invoice, number=number))


@company_required("orders.view_creditnote")
def credit_note_pdf(request, number):
    return factures.credit_note_response(get_object_or_404(CreditNote, number=number))


@require_POST
@company_required("payments.change_paymentalert")
def alert_resolve(request, pk):
    alert = get_object_or_404(PaymentAlert, pk=pk)
    if alert.resolved_at is None:
        alert.resolved_at = timezone.now()
        alert.resolved_by = request.user
        alert.save(update_fields=["resolved_at", "resolved_by"])
        journal.record(
            journal.Action.PAYMENT, actor=request.user, obj=alert, note="Alerte traitée", request=request
        )
        messages.success(request, "Alerte marquée comme traitée.")
    return redirect("company:orders")
