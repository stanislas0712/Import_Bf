import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalogue.models import Product, ProductVariant
from apps.catalogue.templatetags.store import ORDER_STEP_ICONS
from apps.comptes.confidentialite import mask_phone
from apps.comptes.telephone import PhoneError, normalize_phone
from apps.paiements import services as payments
from apps.paiements.models import Credit

from . import services
from .cart import MAX_QTY, Cart
from .models import Order

S = Order.Status

# Ce qui se passe maintenant, dit au client sous la frise de suivi.
NEXT_STEP = {
    S.PENDING_DEPOSIT: "Payez l’acompte pour lancer l’achat en Chine.",
    S.DEPOSIT_PAID: "Acompte reçu : nous transmettons votre commande à notre partenaire en Chine.",
    S.SENT_TO_SUPPLIER: "Notre partenaire en Chine achète vos produits.",
    S.PURCHASED: "Vos produits sont achetés et seront bientôt expédiés vers Ouagadougou.",
    S.SHIPPED: "Vos produits sont en route vers Ouagadougou.",
    S.ARRIVED: "Votre commande est arrivée : payez le solde pour la recevoir.",
    S.BALANCE_PAID: "Solde reçu : présentez votre code de remise pour recevoir la commande.",
    S.DELIVERED: "Commande remise. Merci pour votre confiance !",
}


def _qty(value, default=1):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _cart_context(request):
    cart = Cart(request)
    lines = cart.lines()
    subtotal = cart.subtotal(lines)
    deposit = services.compute_deposit(lines, subtotal)
    return {
        "lines": lines,
        "subtotal": subtotal,
        "deposit": deposit,
        "balance": subtotal - deposit,
        "cart_count": cart.count,
    }


def cart_view(request):
    return render(request, "commandes/cart.html", _cart_context(request))


def cart_drawer(request):
    """Contenu du panier latéral (chargé par htmx). Sans JavaScript, le lien mène à /panier/."""
    return render(request, "commandes/_tiroir.html", _cart_context(request))


def deposit_preview(request):
    """Encadré « acompte maintenant / solde à l'arrivée » de la fiche produit, pour la
    variante et la quantité choisies (htmx). Mêmes montants que le panier."""
    product = get_object_or_404(
        Product, reference=request.GET.get("product", ""), status=Product.Status.PUBLISHED
    )
    variant = None
    if request.GET.get("variant", "").isdigit():
        variant = ProductVariant.objects.filter(
            pk=request.GET["variant"], product=product, is_active=True
        ).first()
    quantity = min(
        max(_qty(request.GET.get("quantity"), product.min_order_qty), product.min_order_qty, 1), MAX_QTY
    )
    return render(request, "commandes/_acompte.html", {"quote": services.quote(product, variant, quantity)})


@require_POST
def cart_add(request):
    product = get_object_or_404(
        Product, reference=request.POST.get("product", ""), status=Product.Status.PUBLISHED
    )
    variant = None
    if request.POST.get("variant"):
        if not request.POST["variant"].isdigit():
            raise Http404
        variant = get_object_or_404(
            ProductVariant, pk=request.POST["variant"], product=product, is_active=True
        )
    quantity = max(_qty(request.POST.get("quantity"), product.min_order_qty), 1)
    cart = Cart(request)
    cart.add(product, quantity, variant)
    if request.POST.get("buy_now"):
        return redirect("orders:checkout")
    if request.htmx:
        response = render(request, "commandes/_cart_badge.html", {"cart_count": cart.count, "oob": True})
        response["HX-Trigger"] = "cart-added"
        return response
    messages.success(request, f"« {product.name} » ajouté au panier.")
    return redirect("orders:cart")


@require_POST
def cart_update(request, key):
    cart = Cart(request)
    if "remove" in request.POST:
        cart.remove(key)
    else:
        quantity = _qty(request.POST.get("quantity"))
        # Boutons − / + de la page panier : la quantité saisie, plus ou moins une pièce.
        if request.POST.get("delta") in ("-1", "1"):
            quantity = max(quantity + int(request.POST["delta"]), 0)
        cart.set(key, quantity)
    if request.htmx and request.POST.get("from") == "tiroir":
        return render(request, "commandes/_tiroir.html", {**_cart_context(request), "oob": True})
    if request.htmx and request.POST.get("from") == "panier":
        return render(request, "commandes/_panier.html", {**_cart_context(request), "oob": True})
    return redirect("orders:cart")


@login_required
def checkout(request):
    cart = Cart(request)
    lines = cart.lines()
    if not lines:
        messages.info(request, "Votre panier est vide.")
        return redirect("orders:cart")
    user = request.user
    data = {
        "delivery_method": request.POST.get("delivery_method", Order.Delivery.PICKUP),
        "contact_name": request.POST.get("contact_name", user.get_full_name()).strip()[:150],
        "contact_phone": request.POST.get("contact_phone", user.phone).strip()[:20],
        "address": request.POST.get("address", "").strip()[:255],
        "note": request.POST.get("note", "").strip()[:255],
    }
    if data["delivery_method"] not in Order.Delivery.values:
        data["delivery_method"] = Order.Delivery.PICKUP
    error = None
    if request.method == "POST":
        if not data["contact_name"] or not data["contact_phone"]:
            error = "Indiquez le nom et le téléphone du destinataire."
        else:
            try:
                data["contact_phone"] = normalize_phone(data["contact_phone"])
            except PhoneError as exc:
                error = f"Téléphone du destinataire : {exc}"
        if not error:
            try:
                order = services.create_order(client=user, lines=lines, **data)
            except services.OrderError as exc:
                error = str(exc)
            else:
                cart.clear()
                messages.success(
                    request, f"Commande {order.number} enregistrée. Payez l’acompte pour la valider."
                )
                return redirect("orders:detail", number=order.number)
    subtotal = cart.subtotal(lines)
    fee = services.delivery_fee(data["delivery_method"])
    # Montants pour chaque mode de remise : le récapitulatif suit le choix sans recharger la page.
    options = {}
    for method in Order.Delivery.values:
        total = subtotal + services.delivery_fee(method)
        deposit = services.compute_deposit(lines, total)
        options[method] = {
            "fee": services.delivery_fee(method),
            "total": total,
            "deposit": deposit,
            "balance": total - deposit,
        }
    return render(
        request,
        "commandes/checkout.html",
        {
            "lines": lines,
            "data": data,
            "error": error,
            "subtotal": subtotal,
            "delivery_fee": fee,
            "home_fee": settings.DELIVERY_FEE_XOF,
            "amounts": options[data["delivery_method"]],
            "amounts_by_method": options,
            "delivery_choices": Order.Delivery.choices,
        },
    )


@login_required
def order_list(request):
    orders = request.user.orders.prefetch_related("items__product__images")
    status = request.GET.get("statut")
    if status in Order.Status.values:
        orders = orders.filter(status=status)
    return render(
        request,
        "commandes/order_list.html",
        {"orders": orders, "status": status, "statuses": Order.Status.choices},
    )


@login_required
def order_detail(request, number):
    order = get_object_or_404(
        Order.objects.prefetch_related("items__product__images", "status_logs"),
        number=number,
        client=request.user,
    )
    reached = {log.to_status for log in order.status_logs.all()} | {order.status}
    dates = {log.to_status: log.created_at for log in order.status_logs.all()}
    # Arrivée prévue : acompte payé + délai maximal annoncé à la commande.
    expected = None
    if order.estimated_days_max and S.DEPOSIT_PAID in dates and S.ARRIVED not in reached:
        expected = timezone.localtime(dates[S.DEPOSIT_PAID]).date() + timedelta(days=order.estimated_days_max)
    timeline = [
        {
            "status": s,
            "label": s.label,
            "icon": ORDER_STEP_ICONS[s],
            "done": s in reached,
            "current": s == order.status,
            "date": dates.get(s),
            "expected": expected if s == S.ARRIVED else None,
        }
        for s in services.TIMELINE
    ]
    position = next((i for i, step in enumerate(timeline) if step["current"]), 0)
    kind = payments.kind_for(order)
    return render(
        request,
        "commandes/order_detail.html",
        {
            "order": order,
            # Reste à payer pour l'étape en cours, avoir déjà réservé déduit.
            "due": payments.round_up_5(payments.due_amount(order, kind)) if kind else 0,
            "timeline": timeline,
            "position": position + 1,
            "progress": position / (len(timeline) - 1),
            "next_step": NEXT_STEP.get(order.status, ""),
            "expected": expected,
            "payments": order.payments.exclude(status="initiated"),
            "pending_payment": order.payments.filter(status="pending").first(),
            "credit": Credit.balance(request.user),
            "operators": [("orange", "Orange Money"), ("moov", "Moov Money")],
            # Clé d'idempotence du formulaire de paiement : un envoi en double ne paie pas deux fois.
            "pay_key": secrets.token_urlsafe(16),
            "debit_phone": mask_phone(request.user.phone),
        },
    )
