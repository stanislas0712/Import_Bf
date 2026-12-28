from django.db import transaction

from apps.backoffice.models import ExchangeRate, FreightMode, FreightRate, PricingSettings
from apps.journal import services as journal
from apps.notifications import services as notifications

from .devis import pricing_detail, split_lines
from .models import Order, OrderItem, OrderStatusLog

S = Order.Status

ALLOWED_TRANSITIONS = {
    S.DRAFT: {S.TO_CONFIRM, S.PENDING_PAYMENT, S.CANCELLED},
    S.TO_CONFIRM: {S.PENDING_PAYMENT, S.CANCELLED},
    S.PENDING_PAYMENT: {S.PAID, S.CANCELLED, S.EXPIRED},
    # Une commande payée n'est plus « annulée » : elle est remboursée (avoir ou Mobile Money).
    S.PAID: {S.PROCESSING, S.REFUNDING},
    # Retour à « Payée » : la mission qui l'achetait a été annulée (une autre la reprendra).
    S.PROCESSING: {S.AWAITING_DELIVERY, S.UNAVAILABLE, S.REFUNDING, S.PAID},
    # Produit introuvable chez le fournisseur : nouvel essai d'achat ou remboursement.
    S.UNAVAILABLE: {S.PROCESSING, S.REFUNDING},
    S.AWAITING_DELIVERY: {S.DELIVERED},
    S.DELIVERED: {S.COMPLETED, S.DISPUTED},
    S.DISPUTED: {S.COMPLETED, S.REFUNDING},
    S.REFUNDING: {S.REFUNDED, S.COMPLETED},
    S.COMPLETED: set(),
    S.CANCELLED: set(),
    S.EXPIRED: set(),
    S.REFUNDED: set(),
}

# Statuts qu'aucune action manuelle ne peut atteindre : le paiement (« Payée »), le
# traitement et l'attente de livraison, qui suivent les missions, les colis et la réception
# (lot 6), la remise contre le code du client (« Livrée »), la fin d'un remboursement
# (« Remboursée ») et l'expiration (tâche planifiée, RG-PAY-04).
AUTOMATIC_STATUSES = {S.PAID, S.PROCESSING, S.AWAITING_DELIVERY, S.DELIVERED, S.REFUNDED, S.EXPIRED}

# Frise de suivi montrée au client : cinq grandes étapes ; le détail est donné par colis.
TIMELINE = [S.PENDING_PAYMENT, S.PAID, S.PROCESSING, S.AWAITING_DELIVERY, S.DELIVERED]
TIMELINE_STEP = {
    S.DRAFT: S.PENDING_PAYMENT,
    S.TO_CONFIRM: S.PENDING_PAYMENT,
    S.PENDING_PAYMENT: S.PENDING_PAYMENT,
    S.PAID: S.PAID,
    S.PROCESSING: S.PROCESSING,
    S.AWAITING_DELIVERY: S.AWAITING_DELIVERY,
    S.DELIVERED: S.DELIVERED,
    S.COMPLETED: S.DELIVERED,
}
# Historique d'avant le lot 6 (E3) : étape de la frise de chaque ancien statut.
LEGACY_TIMELINE_STEP = {
    **dict.fromkeys(
        (
            "purchase_pending",
            "purchase_confirmed",
            "preparing",
            "shipped",
            "in_transit",
            "arrived",
            "in_customs",
            "cleared",
        ),
        S.PROCESSING,
    ),
    "out_for_delivery": S.AWAITING_DELIVERY,
}


class OrderError(Exception):
    pass


def quote(product, variant, quantity: int) -> dict:
    """Ce que le client paiera pour une ligne, en une seule fois.

    Même calcul que le panier (prix au palier) : la fiche produit affiche exactement le
    montant qui sera demandé.
    """
    from .cart import CartLine

    line = CartLine(key="", product=product, variant=variant, quantity=quantity)
    return {"quantity": quantity, "unit": line.unit_price_xof, "total": line.line_total_xof}


def delivery_fee(method, zone=None) -> int:
    """Frais de remise : retrait gratuit ; livraison selon la zone (RG-PRX-07)."""
    if method != Order.Delivery.HOME:
        return 0
    if zone is None or not zone.is_active:
        raise OrderError("Choisissez votre zone de livraison.")
    return zone.fee_xof


@transaction.atomic
def pricing_snapshot() -> dict:
    """Versions et valeurs des réglages de prix en vigueur (copie figée dans la commande)."""
    pricing, rate = PricingSettings.current(), ExchangeRate.current()
    snapshot = {
        "exchange_rate": {"id": rate.pk, "cny_to_xof": str(rate.cny_to_xof)} if rate else None,
        "pricing_settings": (
            {
                "id": pricing.pk,
                "margin_rate": str(pricing.margin_rate),
            }
            if pricing
            else None
        ),
        "freight": {},
    }
    for mode in FreightMode.values:
        freight = FreightRate.current(mode=mode)
        if freight:
            snapshot["freight"][mode] = {"id": freight.pk, "price_per_kg_xof": freight.price_per_kg_xof}
    return snapshot


def create_order(
    *, client, lines, delivery_method, contact_name, contact_phone, address="", note="", delivery_zone=None
):
    if not lines:
        raise OrderError("Votre panier est vide.")
    for line in lines:
        if line.below_minimum:
            raise OrderError(
                f"« {line.product.name} » : minimum {line.product.min_order_qty} pièces par commande."
            )
    if delivery_method == Order.Delivery.HOME and not address.strip():
        raise OrderError("Indiquez l’adresse de livraison.")
    _, to_confirm = split_lines(lines)
    if to_confirm:  # RG-DEV-01 : seule une variante confirmée récemment se paie directement
        raise OrderError(
            f"« {to_confirm[0].product.name} » est à confirmer par le fournisseur : demandez un devis "
            "ou commandez seulement les articles disponibles."
        )

    subtotal = sum(line.line_total_xof for line in lines)
    fee = delivery_fee(delivery_method, delivery_zone)
    total = subtotal + fee
    home = delivery_method == Order.Delivery.HOME
    order = Order.objects.create(
        client=client,
        delivery_method=delivery_method,
        delivery_zone=delivery_zone if home else None,
        delivery_zone_name=delivery_zone.name if home else "",
        contact_name=contact_name,
        contact_phone=contact_phone,
        address=address,
        note=note,
        subtotal_xof=subtotal,
        delivery_fee_xof=fee,
        total_xof=total,
        estimated_days_max=max((line.product.estimated_days_max or 0) for line in lines) or None,
        pricing_snapshot=pricing_snapshot(),
    )
    OrderItem.objects.bulk_create(
        OrderItem(
            order=order,
            product=line.product,
            variant=line.variant,
            product_name=line.product.name,
            variant_label=str(line.variant) if line.variant else "",
            unit_price_xof=line.unit_price_xof,
            quantity=line.quantity,
            pricing_detail=pricing_detail(line.product, line.variant, line.unit_price_xof, line.quantity),
        )
        for line in lines
    )
    OrderStatusLog.objects.create(order=order, to_status=order.status, changed_by=client)
    return order


@transaction.atomic
def change_status(order: Order, to_status, *, by=None, note="", code_verified=False):
    """Fait avancer la commande (RG-CMD-06). « Livrée » passe obligatoirement par le code de
    remise de la dernière livraison (apps.expeditions.livraisons.confirm)."""
    # Verrou sur la ligne : deux changements simultanés ne peuvent pas partir du même statut.
    order.status = Order.objects.select_for_update().values_list("status", flat=True).get(pk=order.pk)
    if to_status not in ALLOWED_TRANSITIONS[S(order.status)]:
        raise OrderError(
            f"Passage impossible de « {order.get_status_display()} » à « {S(to_status).label} »."
        )
    if to_status == S.DELIVERED and not code_verified:
        raise OrderError("Remise impossible sans le code de remise du client.")
    from_status = order.status
    order.status = to_status
    order.save(update_fields=["status", "updated_at"])
    OrderStatusLog.objects.create(
        order=order, from_status=from_status, to_status=to_status, changed_by=by, note=note
    )
    if to_status == S.PAID:
        from . import factures
        from .models import SalesBatch

        # RG-CMD-01 : une commande payée pendant qu'un lot est ouvert lui est rattachée.
        if order.batch_id is None and (batch := SalesBatch.current()) is not None:
            order.batch = batch
            order.save(update_fields=["batch", "updated_at"])

        factures.issue(order)
        notifications.order_paid_to_team(order)
    # « En attente de livraison » : le SMS part avec le code de chaque livraison (expeditions).
    if to_status != S.AWAITING_DELIVERY:
        notifications.order_status_changed(order, to_status)
    journal.record(
        journal.Action.ORDER_STATUS,
        actor=by,
        obj=order,
        changes={"status": [from_status, to_status]},
        note=note,
    )
    return order
