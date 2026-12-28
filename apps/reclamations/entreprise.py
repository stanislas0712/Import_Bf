"""Espace entreprise : réclamations, ruptures à régler, remboursements à valider (lot 8).

Droits :
- réclamations : voir `claims.view_claim`, répondre `claims.change_claim` (domaine « commandes ») ;
- remboursements : voir `payments.view_manualoperation`, demander `payments.peut_rembourser`,
  valider ou rejeter `payments.peut_valider_remboursement`, jamais sa propre demande (RG-ACC-04).
Chaque refus est vérifié côté serveur ; fournisseurs et clients reçoivent une 404.
"""

import secrets

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Avg, Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.achats.entreprise import serve_file
from apps.achats.models import StockoutCase
from apps.commandes.models import Order, OrderItem
from apps.comptes.acces import company_required
from apps.paiements import operations
from apps.paiements.models import ManualOperation
from apps.paiements.services import PaymentError

from . import services
from .models import Claim, Review

OP = ManualOperation
PAGE_SIZE = 30


def _need(request, perm):
    if not request.user.has_perm(perm):
        raise PermissionDenied


# --- Réclamations -------------------------------------------------------------------------------


@company_required("claims.view_claim")
def claims(request):
    status = request.GET.get("statut", "")
    queryset = Claim.objects.select_related("order_item__order", "client")
    if status in Claim.Status.values:
        queryset = queryset.filter(status=status)
    else:
        status = ""
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "entreprise/reclamations.html",
        {"page": page, "status": status, "statuses": Claim.Status.choices},
    )


@company_required("claims.view_review")
def reviews(request):
    """Avis des clients, les plus récents d'abord ; filtre par note."""
    queryset = Review.objects.select_related("order_item__order", "client")
    rating = request.GET.get("note", "")
    summary = Review.objects.aggregate(count=Count("pk"), average=Avg("rating"))
    if rating in {"1", "2", "3", "4", "5"}:
        queryset = queryset.filter(rating=int(rating))
    else:
        rating = ""
    page = Paginator(queryset, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(
        request,
        "entreprise/avis.html",
        {"page": page, "rating": rating, "ratings": ["5", "4", "3", "2", "1"], "summary": summary},
    )


@company_required("claims.view_claim")
def claim_detail(request, number):
    claim = get_object_or_404(
        Claim.objects.select_related("order_item__order", "client", "decided_by", "operation"), number=number
    )
    if request.method == "POST":
        _need(request, "claims.change_claim")
        action = request.POST.get("action")
        data = request.POST
        try:
            if action in ("accepter", "refuser"):
                services.decide(
                    claim,
                    request.user,
                    accept=action == "accepter",
                    remedy=data.get("remedy", ""),
                    amount=data.get("amount"),
                    note=data.get("note", ""),
                    proof=data.get("proof", ""),
                    key=data.get("cle", ""),
                )
                messages.success(request, "Réponse enregistrée.")
            elif action == "redemander":
                services.request_again(
                    claim, request.user, proof=data.get("proof", ""), key=data.get("cle", "")
                )
                messages.success(request, "Nouvelle demande envoyée : une autre personne doit la valider.")
            elif action == "remplacement":
                services.replacement_done(claim, request.user, note=data.get("note", ""))
                messages.success(request, "Remplacement remis : réclamation réglée.")
            else:
                messages.error(request, "Action inconnue : rechargez la page.")
        except services.ClaimError as exc:
            messages.error(request, str(exc))
        return redirect("company:claim", number=claim.number)
    item = claim.order_item
    return render(
        request,
        "entreprise/reclamation.html",
        {
            "claim": claim,
            "item": item,
            "order": item.order,
            "photos": claim.photos.all(),
            "paid": operations.line_paid(item),
            "refundable": operations.line_refundable(item),
            "remedies": Claim.Wish.choices,
            "key": secrets.token_urlsafe(16),
        },
    )


@company_required("claims.view_claim")
def claim_photo(request, number, photo_id):
    claim = get_object_or_404(Claim, number=number)
    return serve_file(get_object_or_404(claim.photos, pk=photo_id).file)


# --- Paiements et remboursements ----------------------------------------------------------------


def _operations_context(request):
    to_validate = OP.objects.filter(status=OP.Status.REQUESTED).select_related(
        "order", "order_item", "requested_by"
    )
    stockouts = StockoutCase.objects.filter(status=StockoutCase.Status.OPEN).select_related(
        "order_item__order"
    )
    history = OP.objects.exclude(status=OP.Status.REQUESTED).select_related(
        "order", "requested_by", "decided_by"
    )
    return {
        "to_validate": to_validate,
        "to_request": [c for c in stockouts if c.choice and not c.operation_id],
        "waiting_client": [c for c in stockouts if not c.choice],
        "page": Paginator(history, PAGE_SIZE).get_page(request.GET.get("page")),
        "modes": OP.Mode.choices,
        "key": secrets.token_urlsafe(16),
        "can_request": request.user.has_perm(operations.PERMISSION),
        "can_validate": request.user.has_perm(operations.VALIDATION),
    }


@company_required("payments.view_manualoperation")
def refunds(request):
    return render(request, "entreprise/remboursements.html", _operations_context(request))


@require_POST
@company_required("payments.view_manualoperation")
def refund_action(request):
    data = request.POST
    action = data.get("action")
    try:
        if action in ("valider", "rejeter"):
            _need(request, operations.VALIDATION)
            op = get_object_or_404(OP, pk=data.get("operation"))
            if action == "valider":
                operations.approve(op, by=request.user, request=request)
                messages.success(
                    request, f"{op.get_kind_display()} de {op.amount_xof} FCFA validé et exécuté."
                )
            else:
                operations.reject(op, by=request.user, reason=data.get("reason", ""), request=request)
                messages.info(request, "Demande rejetée.")
        elif action == "rupture":
            _need(request, operations.PERMISSION)
            case = get_object_or_404(StockoutCase, pk=data.get("case"))
            services.request_stockout(
                case, request.user, proof=data.get("proof", ""), key=data.get("cle", "")
            )
            messages.success(request, "Demande envoyée : une autre personne doit la valider.")
        elif action == "demander":
            _need(request, operations.PERMISSION)
            order = Order.objects.filter(number=(data.get("order") or "").strip().upper()).first()
            if order is None:
                raise PaymentError("Commande introuvable : vérifiez son numéro, par exemple CB-1A2B3C4D.")
            item = None
            if data.get("line"):
                item = OrderItem.objects.filter(order=order, pk=data.get("line")).first()
            try:
                amount = int((data.get("amount") or "").replace(" ", ""))
            except ValueError:
                raise PaymentError("Indiquez le montant en FCFA entiers, par exemple 3000.") from None
            operations.request_refund(
                order,
                amount=amount,
                mode=data.get("mode", ""),
                reason=data.get("reason", ""),
                proof=data.get("proof", ""),
                by=request.user,
                key=data.get("cle", ""),
                order_item=item,
                request=request,
            )
            messages.success(request, "Demande envoyée : une autre personne doit la valider.")
        else:
            messages.error(request, "Action inconnue : rechargez la page.")
    except (PaymentError, services.ClaimError) as exc:
        messages.error(request, str(exc))
    return redirect("company:refunds")
