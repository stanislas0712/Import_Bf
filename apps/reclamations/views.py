"""Espace client : signaler un problème sur un article reçu, choisir le règlement d'une rupture.

Un client ne voit que ses commandes : toute autre commande renvoie 404 (RG-ACC-03).
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.achats.models import StockoutCase
from apps.commandes.models import Order, OrderItem

from . import services
from .models import Claim


def _order(request, number):
    return get_object_or_404(Order, number=number, client=request.user)


@login_required
def claim_new(request, number):
    order = _order(request, number)
    lines = [(item, services.claimable(item), services.deadline(item)) for item in order.items.all()]
    lines = [line for line in lines if line[1] > 0]
    form = {}
    if request.method == "POST":
        form = request.POST
        item = next((i for i, _, _ in lines if str(i.pk) == form.get("line")), None)
        try:
            if item is None:
                raise services.ClaimError("Choisissez l’article concerné.")
            claim = services.open_claim(
                request.user,
                item,
                kind=form.get("kind", ""),
                quantity=form.get("quantity"),
                description=form.get("description", ""),
                wish=form.get("wish", ""),
                photos=request.FILES.getlist("photos"),
            )
        except services.ClaimError as exc:
            messages.error(request, str(exc))
        else:
            messages.success(
                request, f"Réclamation {claim.number} envoyée. L’équipe vous répond ici et par SMS."
            )
            return redirect("orders:detail", number=order.number)
    return render(
        request,
        "commandes/reclamation.html",
        {
            "order": order,
            "lines": lines,
            "kinds": Claim.Kind.choices,
            "wishes": Claim.Wish.choices,
            "form": form,
            "days": services.claim_days(),
            "max_photos": services.MAX_PHOTOS,
        },
    )


@login_required
def claim_list(request):
    claims = Claim.objects.filter(client=request.user).select_related("order_item__order")
    return render(request, "commandes/reclamations.html", {"claims": claims})


@require_POST
@login_required
def stockout_choice(request, number, pk):
    order = _order(request, number)
    case = get_object_or_404(StockoutCase, pk=pk, order_item__order=order)
    try:
        services.choose(case, request.user, request.POST.get("choice", ""))
    except services.ClaimError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Choix enregistré : l’équipe règle votre dossier.")
    return redirect("orders:detail", number=order.number)


@require_POST
@login_required
def review_new(request, number, pk):
    """Avis sur un article reçu, depuis le détail de la commande."""
    order = _order(request, number)
    item = get_object_or_404(OrderItem, pk=pk, order=order)
    try:
        services.leave_review(
            request.user, item, rating=request.POST.get("rating"), comment=request.POST.get("comment", "")
        )
    except services.ClaimError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, "Merci pour votre avis : il aide l’équipe à choisir ses produits.")
    return redirect("orders:detail", number=order.number)
