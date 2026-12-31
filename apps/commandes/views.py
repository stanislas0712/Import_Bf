import secrets
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.achats.models import StockoutCase
from apps.backoffice.models import DeliveryZone
from apps.catalogue.models import Product, ProductVariant
from apps.catalogue.templatetags.store import ORDER_STEP_ICONS
from apps.comptes.confidentialite import mask_phone
from apps.comptes.telephone import PhoneError, display_phone, normalize_phone
from apps.expeditions import services as shipments
from apps.paiements import services as payments
from apps.paiements.models import Credit
from apps.reclamations import services as claims
from apps.reclamations.models import Claim

from . import devis, factures, services
from .cart import MAX_QTY, Cart
from .models import CreditNote, Invoice, Order, Quotation

S = Order.Status

# Ce qui se passe maintenant, dit au client sous la frise de suivi.
NEXT_STEP = {
    S.TO_CONFIRM: "Nous vérifions la disponibilité de vos produits en Chine avant le paiement.",
    S.PENDING_PAYMENT: "Payez votre commande en une fois pour lancer l’achat en Chine.",
    S.PAID: "Paiement reçu : nous transmettons votre commande à notre partenaire en Chine.",
    S.PROCESSING: "Votre commande est en cours : achat en Chine, colis, transport puis dédouanement. "
    "Le détail de chaque colis est ci-dessous.",
    S.AWAITING_DELIVERY: "Votre commande est prête : présentez le code de remise reçu par SMS "
    "pour la recevoir.",
    S.DELIVERED: "Commande livrée. Merci pour votre confiance !",
    S.COMPLETED: "Commande terminée. Merci pour votre confiance !",
    S.DISPUTED: "Votre réclamation est en cours de traitement.",
    S.REFUNDING: "Le remboursement de votre commande est en cours.",
    S.EXPIRED: "Commande expirée, faute de paiement dans le délai. Repassez-la depuis le catalogue : "
    "les prix seront ceux du jour.",
    S.UNAVAILABLE: "Un produit n’est plus disponible chez notre partenaire : nous cherchons une solution "
    "ou nous vous remboursons.",
}


def _qty(value, default=1):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _cart_context(request):
    cart = Cart(request)
    lines = cart.lines()
    return {
        "lines": lines,
        "subtotal": cart.subtotal(lines),
        "cart_count": cart.count,
        "to_confirm": [line for line in lines if not line.available_now],
        "below_minimum": any(line.below_minimum for line in lines),
    }


def cart_view(request):
    return render(request, "commandes/cart.html", _cart_context(request))


def cart_drawer(request):
    """Contenu du panier latéral (chargé par htmx). Sans JavaScript, le lien mène à /panier/."""
    return render(request, "commandes/_tiroir.html", _cart_context(request))


def price_preview(request):
    """Encadré « à payer en une fois » de la fiche produit, pour la variante et la quantité
    choisies (htmx). Même montant que le panier."""
    product = get_object_or_404(
        Product, reference=request.GET.get("product", ""), status=Product.Status.PUBLISHED
    )
    variant = None
    if request.GET.get("variant", "").isdigit():
        variant = ProductVariant.objects.filter(
            pk=request.GET["variant"], product=product, is_active=True, out_of_stock=False
        ).first()
    quantity = min(
        max(_qty(request.GET.get("quantity"), product.min_order_qty), product.min_order_qty, 1), MAX_QTY
    )
    return render(request, "commandes/_montant.html", {"quote": services.quote(product, variant, quantity)})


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
            ProductVariant, pk=request.POST["variant"], product=product, is_active=True, out_of_stock=False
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
    ready_lines, to_confirm = devis.split_lines(lines)
    user = request.user
    data = {
        "delivery_method": request.POST.get("delivery_method", Order.Delivery.PICKUP),
        "contact_name": request.POST.get("contact_name", user.get_full_name()).strip()[:150],
        "contact_phone": request.POST.get("contact_phone", display_phone(user.phone)).strip()[:20],
        "address": request.POST.get("address", "").strip()[:255],
        "note": request.POST.get("note", "").strip()[:255],
    }
    if data["delivery_method"] not in Order.Delivery.values:
        data["delivery_method"] = Order.Delivery.PICKUP
    # Zones proposées (RG-PRX-07) ; sans zone active, la livraison à domicile n'est pas proposée.
    zones = list(DeliveryZone.objects.filter(is_active=True))
    zone_id = request.POST.get("delivery_zone", "")
    data["delivery_zone"] = next((z for z in zones if str(z.pk) == zone_id), zones[0] if zones else None)
    if len(zones) > 1 and not zone_id:
        data["delivery_zone"] = None  # au client de choisir : pas de frais d'une zone imposée
    if not zones:
        data["delivery_method"] = Order.Delivery.PICKUP
    home = data["delivery_method"] == Order.Delivery.HOME
    error = None
    # E-mail confirmé avant la première commande (cahier v2, § 2).
    email_to_verify = not user.email_verified
    if request.method == "POST" and email_to_verify:
        error = (
            "Confirmez d'abord votre adresse e-mail : ouvrez le lien envoyé à "
            f"{user.email or 'votre adresse'}, ou demandez-en un nouveau ci-dessous."
        )
    elif request.method == "POST":
        if not data["contact_name"] or not data["contact_phone"]:
            error = "Indiquez le nom et le téléphone du destinataire."
        elif home and data["delivery_zone"] is None:
            error = "Choisissez votre zone de livraison."
        else:
            try:
                data["contact_phone"] = normalize_phone(data["contact_phone"])
            except PhoneError as exc:
                error = f"Téléphone du destinataire : {exc}"
        action = request.POST.get("action", "commander")
        if not error and action == "devis":
            # RG-DEV-05 : devis pour tout le panier.
            try:
                quotation = devis.request_quote(client=user, lines=lines, **data)
            except devis.QuotationError as exc:
                error = str(exc)
            else:
                cart.clear()
                messages.success(
                    request,
                    f"Devis {quotation.number} demandé. Nous confirmons la disponibilité en Chine "
                    "et vous l’envoyons par e-mail et SMS.",
                )
                return redirect("orders:quotation", number=quotation.number)
        elif not error and not ready_lines:
            error = (
                "Aucun article n’est confirmé disponible pour l’instant : demandez un devis pour le panier."
            )
        elif not error:
            # RG-DEV-05 : paiement immédiat des seuls articles disponibles ; les autres restent au panier.
            try:
                order = services.create_order(client=user, lines=ready_lines, **data)
            except services.OrderError as exc:
                error = str(exc)
            else:
                for line in ready_lines:
                    cart.remove(line.key)
                messages.success(
                    request, f"Commande {order.number} enregistrée. Payez-la en une fois pour la valider."
                )
                if to_confirm:
                    messages.info(request, "Les articles à confirmer sont restés dans votre panier.")
                return redirect("orders:detail", number=order.number)
    subtotal = cart.subtotal(ready_lines if to_confirm and ready_lines else lines)
    # Montants pour chaque mode de remise et chaque zone : le récapitulatif suit le choix
    # sans recharger la page.
    # « total » : ce qui se paie tout de suite ; « quote_total » : estimation du devis (tout le panier).
    cart_subtotal = cart.subtotal(lines)

    def amounts(fee):
        return {"fee": fee, "total": subtotal + fee, "quote_total": cart_subtotal + fee}

    options = {"pickup": amounts(0), **{f"zone:{zone.pk}": amounts(zone.fee_xof) for zone in zones}}
    if home and data["delivery_zone"] is None:
        current = {"fee": None, "total": None, "quote_total": None}
    else:
        current = options[f"zone:{data['delivery_zone'].pk}" if home else "pickup"]
    below_minimum = [line for line in lines if line.below_minimum]
    return render(
        request,
        "commandes/checkout.html",
        {
            "lines": lines,
            "data": data,
            "error": error,
            "subtotal": subtotal,
            "zones": zones,
            "min_zone_fee": min((z.fee_xof for z in zones), default=None),
            "amounts": current,
            "amounts_by_method": options,
            "delivery_choices": Order.Delivery.choices,
            "email_to_verify": email_to_verify,
            "below_minimum": below_minimum,
            "blocked": email_to_verify or bool(below_minimum),
            "ready_lines": ready_lines,
            "to_confirm": to_confirm,
            "cart_subtotal": cart_subtotal,
            "quote_hours": devis.validity_hours(),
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
        {
            "orders": orders,
            "status": status,
            # Filtres : seulement les statuts que le client a réellement (21 statuts au total).
            "statuses": [
                (value, label)
                for value, label in Order.Status.choices
                if value in set(request.user.orders.values_list("status", flat=True))
            ],
            "has_invoices": Invoice.objects.filter(order__client=request.user).exists(),
        },
    )


def _step(status):
    """Étape de la frise d'un statut, y compris ceux d'avant le lot 6 (historique, E3)."""
    if status in services.LEGACY_TIMELINE_STEP:
        return services.LEGACY_TIMELINE_STEP[status]
    return services.TIMELINE_STEP.get(S(status))


def _timeline(order):
    """Frise simplifiée en cinq étapes ; le détail est donné par colis et par livraison."""
    steps = services.TIMELINE
    logs = list(order.status_logs.all())
    # Une commande annulée, en litige ou en remboursement reste sur la dernière étape atteinte.
    reached = [step for log in logs if (step := _step(log.to_status)) is not None]
    current = services.TIMELINE_STEP.get(S(order.status)) or (reached[-1] if reached else steps[0])
    position = steps.index(current)
    dates = {}
    for log in logs:
        step = _step(log.to_status)
        if step is not None:
            dates.setdefault(step, log.created_at)
    # Arrivée prévue : date du paiement + délai maximal annoncé à la commande.
    expected = None
    if order.estimated_days_max and S.PAID in dates and position < steps.index(S.AWAITING_DELIVERY):
        expected = timezone.localtime(dates[S.PAID]).date() + timedelta(days=order.estimated_days_max)
    timeline = [
        {
            "status": step,
            "label": step.label,
            "icon": ORDER_STEP_ICONS[step],
            "done": i <= position,
            "current": i == position,
            "date": dates.get(step),
            "expected": expected if step == S.AWAITING_DELIVERY else None,
        }
        for i, step in enumerate(steps)
    ]
    return timeline, position, expected


@login_required
def order_detail(request, number):
    order = get_object_or_404(
        Order.objects.prefetch_related("items__product__images", "status_logs"),
        number=number,
        client=request.user,
    )
    timeline, position, expected = _timeline(order)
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
            "invoice": getattr(order, "invoice", None),
            "credit_notes": CreditNote.objects.filter(invoice__order=order).order_by("issued_at"),
            # RG-MIS-04 : articles que le fournisseur n'a pas pu acheter.
            "stockouts": StockoutCase.objects.filter(order_item__order=order).select_related("order_item"),
            # Lot 6 : détail par colis et par livraison, sous la frise simplifiée.
            "parcels": shipments.client_parcels(order),
            "deliveries": order.deliveries.prefetch_related("items__order_item"),
            # Lot 8 : réclamations par ligne, ouvertes dans le délai après la remise.
            "claims": Claim.objects.filter(order_item__order=order).select_related("order_item"),
            "can_claim": any(claims.claimable(item) for item in order.items.all()),
            # Avis : un par article reçu, une seule fois.
            "to_review": [item for item in order.items.all() if claims.reviewable(item)],
        },
    )


@login_required
def invoice_pdf(request, number):
    """Facture PDF d'une commande payée : visible par son client seulement."""
    order = get_object_or_404(Order, number=number, client=request.user)
    invoice = getattr(order, "invoice", None)
    if invoice is None:
        raise Http404("Pas encore de facture : elle est émise au paiement.")
    return factures.pdf_response(invoice)


@login_required
def credit_note_pdf(request, number):
    """Facture d'avoir d'un remboursement : visible par le client de la commande seulement."""
    note = get_object_or_404(CreditNote, number=number, invoice__order__client=request.user)
    return factures.credit_note_response(note)


@login_required
def invoice_list(request):
    """« Mes factures » : factures et avoirs du client, les plus récents d'abord."""
    invoices = Invoice.objects.filter(order__client=request.user).select_related("order")
    notes = CreditNote.objects.filter(invoice__order__client=request.user).select_related("invoice__order")
    documents = sorted(
        [{"kind": "invoice", "doc": i, "order": i.order, "amount": i.total_xof} for i in invoices]
        + [
            {"kind": "credit_note", "doc": n, "order": n.invoice.order, "amount": n.amount_xof} for n in notes
        ],
        key=lambda d: d["doc"].issued_at,
        reverse=True,
    )
    return render(request, "commandes/factures.html", {"documents": documents})


@login_required
def quotation_list(request):
    quotations = request.user.quotations.prefetch_related("lines")
    return render(request, "commandes/devis_liste.html", {"quotations": quotations})


@login_required
def quotation_detail(request, number):
    # Un devis n'est visible que par son client : un autre numéro donne 404 (pas de fuite).
    quotation = get_object_or_404(
        Quotation.objects.prefetch_related("lines__product__images"), number=number, client=request.user
    )
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "accepter":
                order = devis.accept(quotation, request.user)
                messages.success(
                    request,
                    f"Devis accepté : commande {order.number} créée. Payez-la en une fois pour la valider.",
                )
                return redirect("orders:detail", number=order.number)
            if action == "annuler":
                devis.cancel(quotation, request.user, "Annulé par le client")
                messages.info(request, f"Devis {quotation.number} annulé.")
                return redirect("orders:quotations")
        except devis.QuotationError as exc:
            messages.error(request, str(exc))
        return redirect("orders:quotation", number=quotation.number)
    return render(
        request,
        "commandes/devis_detail.html",
        {"quotation": quotation, "lines": quotation.lines.all(), "hours": devis.validity_hours()},
    )
