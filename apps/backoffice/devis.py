"""Espace entreprise : devis des clients (cahier v2, § 4, RG-DEV-02 à RG-DEV-05).

Droits : voir `orders.view_quotation` ; envoyer ou annuler `orders.change_quotation`
(domaine « commandes »). Chaque refus est vérifié côté serveur.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.commandes import devis
from apps.commandes.models import Quotation
from apps.comptes.acces import company_required
from apps.sourcing.models import AvailabilityConfirmation

PAGE_SIZE = 30
S = Quotation.Status


@company_required("orders.view_quotation")
def quotations(request):
    status = request.GET.get("statut", S.REQUESTED)
    queryset = Quotation.objects.select_related("client").prefetch_related("lines")
    if status in S.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    q = request.GET.get("q", "").strip()
    if q:
        queryset = queryset.filter(
            Q(number__icontains=q) | Q(client__last_name__icontains=q) | Q(client__phone__icontains=q)
        )
    if status == S.REQUESTED:
        queryset = queryset.order_by("created_at")  # les plus anciennes demandes d'abord
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "entreprise/devis_liste.html",
        {"page": page, "status": status, "statuses": S.choices, "q": q},
    )


@company_required("orders.view_quotation")
def quotation_detail(request, number):
    quotation = get_object_or_404(
        Quotation.objects.select_related("client", "sent_by", "order"), number=number
    )
    lines = list(quotation.lines.select_related("product", "variant"))
    pending = {
        (c.product_id, c.variant_id)
        for c in AvailabilityConfirmation.objects.filter(
            product__in=[line.product_id for line in lines], status=AvailabilityConfirmation.Status.PENDING
        )
    }
    for line in lines:
        line.available = devis.is_available_now(line.product, line.variant)
        line.confirmed_at = devis.confirmed_at(line.product, line.variant)
        line.waiting = (line.product_id, line.variant_id) in pending
    return render(
        request,
        "entreprise/devis.html",
        {
            "quotation": quotation,
            "lines": lines,
            "ready": all(line.available for line in lines),
            "hours": devis.validity_hours(),
        },
    )


@require_POST
@company_required("orders.view_quotation")
def quotation_action(request, number):
    if not request.user.has_perm("orders.change_quotation"):
        raise PermissionDenied
    quotation = get_object_or_404(Quotation, number=number)
    action = request.POST.get("action")
    try:
        if action == "envoyer":
            devis.price_and_send(quotation, request.user)
            messages.success(
                request,
                f"Devis {quotation.number} envoyé au client, valable {devis.validity_hours()} heures.",
            )
        elif action == "annuler":
            reason = request.POST.get("reason", "").strip()
            if not reason:
                messages.error(request, "Indiquez le motif de l’annulation : le client le lira.")
            else:
                devis.cancel(quotation, request.user, reason)
                messages.info(request, f"Devis {quotation.number} annulé.")
        else:
            messages.error(request, "Action inconnue.")
    except devis.QuotationError as exc:
        messages.error(request, str(exc))
    return redirect("company:quotation", number=quotation.number)
