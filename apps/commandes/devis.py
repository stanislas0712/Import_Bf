"""Devis (cahier v2, § 4) : RG-DEV-01 à RG-DEV-06, RG-PRX-03 et RG-PRX-06.

    Demandé (client) → Envoyé (entreprise, prix figés pour 24 h) → Accepté (commande créée)
    Écarts : Expiré (délai passé), Annulé (client ou entreprise, avant l'acceptation).

Un devis envoyé garde ses prix : ni un nouveau taux, ni un recalcul du catalogue ne changent ses
lignes (RG-PRX-03). La commande créée à l'acceptation reprend ces prix et le détail du calcul.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from apps.backoffice.models import PricingSettings
from apps.catalogue import disponibilite
from apps.catalogue.formats import fcfa_sms
from apps.journal import services as journal
from apps.notifications import services as notifications

from .models import Order, OrderItem, OrderStatusLog, Quotation, QuotationLine

Q = Quotation.Status
DEFAULT_VALIDITY_HOURS = 24


class QuotationError(Exception):
    pass


def validity_hours() -> int:
    """RG-DEV-06 : la durée de validité est un paramètre (24 h par défaut)."""
    current = PricingSettings.current()
    return current.quote_validity_hours if current else DEFAULT_VALIDITY_HOURS


def confirmed_at(product, variant):
    return variant.confirmed_at if variant is not None else product.confirmed_at


def is_available_now(product, variant) -> bool:
    """RG-DEV-01 : confirmé depuis moins de `availability_days` jours → commande directe."""
    if variant is not None and (variant.out_of_stock or not variant.is_active):
        return False
    return disponibilite.is_recent(confirmed_at(product, variant))


def split_lines(lines):
    """RG-DEV-05 : (lignes payables tout de suite, lignes à confirmer)."""
    ready, to_confirm = [], []
    for line in lines:
        (ready if is_available_now(line.product, line.variant) else to_confirm).append(line)
    return ready, to_confirm


def pricing_detail(product, variant, unit_price_xof, quantity) -> dict:
    """Copie du calcul de la fiche pour une ligne (RG-PRX-06) : prix d'achat, taux, paramètres,
    postes, et le prix retenu pour la ligne (variante et palier compris)."""
    breakdown = dict(product.pricing_breakdown or {})
    return {
        "product_id": product.pk,
        "variant_id": variant.pk if variant is not None else None,
        "price_cny": str(
            variant.price_cny if variant is not None and variant.price_cny is not None else product.price_cny
        ),
        "catalog_price_xof": variant.effective_price_xof if variant is not None else product.price_xof,
        "unit_price_xof": unit_price_xof,
        "quantity": quantity,
        "computed_at": timezone.now().isoformat(),
        "breakdown": breakdown,
    }


def _url(name, *args):
    return settings.SITE_URL.rstrip("/") + reverse(name, args=args)


@transaction.atomic
def request_quote(
    *, client, lines, delivery_method, contact_name, contact_phone, address="", note="", delivery_zone=None
):
    """Le client demande un devis pour tout son panier (RG-DEV-02, RG-DEV-05).

    Chaque variante à confirmer part au fournisseur ; l'équipe est prévenue par e-mail.
    """
    from apps.sourcing import services as sourcing

    if not lines:
        raise QuotationError("Votre panier est vide.")
    for line in lines:
        if line.below_minimum:
            raise QuotationError(
                f"« {line.product.name} » : minimum {line.product.min_order_qty} pièces par commande."
            )
    home = delivery_method == Order.Delivery.HOME
    if home and not address.strip():
        raise QuotationError("Indiquez l’adresse de livraison.")
    if home and (delivery_zone is None or not delivery_zone.is_active):
        raise QuotationError("Choisissez votre zone de livraison.")
    quotation = Quotation.objects.create(
        client=client,
        delivery_method=delivery_method,
        delivery_zone=delivery_zone if home else None,
        contact_name=contact_name,
        contact_phone=contact_phone,
        address=address,
        note=note,
    )
    QuotationLine.objects.bulk_create(
        QuotationLine(
            quotation=quotation,
            product=line.product,
            variant=line.variant,
            product_name=line.product.name,
            variant_label=str(line.variant) if line.variant else "",
            quantity=line.quantity,
        )
        for line in lines
    )
    for line in lines:
        if not is_available_now(line.product, line.variant):
            try:
                sourcing.request_confirmation(line.product, line.variant, by=None)
            except sourcing.SourcingError:
                pass  # fiche sans fournisseur actif : l'équipe confirme elle-même
    notifications.email_team(
        f"Devis demandé {quotation.number} – {settings.SITE_NAME}",
        f"{client.get_full_name() or 'Un client'} demande un devis pour {len(lines)} article(s).\n"
        f"Confirmez la disponibilité, puis envoyez le devis :\n"
        f"{_url('company:quotation', quotation.number)}\n\n{settings.SITE_NAME}",
        permission="orders.change_quotation",
    )
    journal.record(
        journal.Action.QUOTATION, actor=client, obj=quotation, changes={"status": ["", Q.REQUESTED]}
    )
    return quotation


def _lock(quotation) -> Quotation:
    return Quotation.objects.select_for_update().get(pk=quotation.pk)


@transaction.atomic
def price_and_send(quotation, by, *, now=None):
    """L'entreprise envoie le devis : prix du catalogue figés pour `validity_hours()` heures.

    Refusé tant qu'une variante n'est pas confirmée ou qu'une fiche n'est plus en vente.
    """
    from apps.catalogue.models import Product

    from .cart import CartLine
    from .services import OrderError, delivery_fee, pricing_snapshot

    quotation = _lock(quotation)
    if quotation.status != Q.REQUESTED:
        raise QuotationError(f"Devis {quotation.get_status_display().lower()} : il ne peut plus être envoyé.")
    lines = list(quotation.lines.select_related("product", "variant"))
    problems = []
    for line in lines:
        product, variant = line.product, line.variant
        if product.status != Product.Status.PUBLISHED or product.price_xof is None:
            problems.append(f"« {line.product_name} » n'est pas en vente")
        elif not is_available_now(product, variant):
            problems.append(
                f"« {line.product_name}{f' – {line.variant_label}' if variant else ''} » n'est pas confirmé"
            )
    if problems:
        raise QuotationError(
            "Envoi impossible : "
            + " ; ".join(problems)
            + ". Faites confirmer la disponibilité ou retirez la ligne."
        )
    subtotal = 0
    for line in lines:
        unit = CartLine(
            key="", product=line.product, variant=line.variant, quantity=line.quantity
        ).unit_price_xof
        line.unit_price_xof = unit
        line.pricing_detail = pricing_detail(line.product, line.variant, unit, line.quantity)
        subtotal += unit * line.quantity
    QuotationLine.objects.bulk_update(lines, ["unit_price_xof", "pricing_detail"])
    now = now or timezone.now()
    try:  # frais de la zone figés à l'envoi, comme les prix (RG-DEV-03, RG-PRX-07)
        fee = delivery_fee(quotation.delivery_method, quotation.delivery_zone)
    except OrderError:
        raise QuotationError(
            "La zone de livraison de ce devis n'est plus proposée : annulez le devis avec ce motif."
        ) from None
    quotation.subtotal_xof = subtotal
    quotation.delivery_fee_xof = fee
    quotation.total_xof = subtotal + fee
    quotation.estimated_days_max = max((line.product.estimated_days_max or 0) for line in lines) or None
    quotation.pricing_snapshot = pricing_snapshot()
    quotation.sent_at, quotation.sent_by = now, by
    quotation.expires_at = now + timedelta(hours=validity_hours())
    quotation.status = Q.SENT
    quotation.save()
    client = quotation.client
    hours = validity_hours()
    notifications.email_user(
        client.email,
        f"Votre devis {quotation.number} – {settings.SITE_NAME}",
        f"Bonjour {client.get_short_name()},\n\nVotre devis est prêt : {fcfa_sms(quotation.total_xof)}, "
        f"transport, douane et transit compris. Il est valable {hours} heures, jusqu'au "
        f"{timezone.localtime(quotation.expires_at):%d/%m/%Y à %H:%M}.\n\n"
        f"{_url('orders:quotation', quotation.number)}\n\n{settings.SITE_NAME}",
        user=client,
    )
    if client.phone:
        notifications.queue_sms(
            client.phone,
            f"{settings.SITE_NAME} : devis {quotation.number} pret, {fcfa_sms(quotation.total_xof)}, "
            f"valable {hours} h. Voir votre compte.",
            kind="order",
            user=client,
        )
    journal.record(
        journal.Action.QUOTATION,
        actor=by,
        obj=quotation,
        changes={"status": [Q.REQUESTED, Q.SENT], "total_xof": [None, quotation.total_xof]},
    )
    return quotation


@transaction.atomic
def accept(quotation, client, *, now=None):
    """RG-DEV-04 : le client accepte en payant. La commande reprend les prix figés du devis."""
    quotation = _lock(quotation)
    if quotation.client_id != client.pk:
        raise QuotationError("Ce devis n'est pas le vôtre.")
    # Expiré mais pas encore marqué par la tâche planifiée : refusé de la même façon.
    if quotation.status == Q.EXPIRED or (
        quotation.status == Q.SENT and quotation.expires_at <= (now or timezone.now())
    ):
        raise QuotationError("Ce devis a expiré : demandez-en un nouveau depuis votre panier.")
    if quotation.status != Q.SENT:
        raise QuotationError(f"Devis {quotation.get_status_display().lower()} : il ne peut pas être accepté.")
    lines = list(quotation.lines.select_related("product"))
    order = Order.objects.create(
        client=quotation.client,
        delivery_method=quotation.delivery_method,
        delivery_zone=quotation.delivery_zone,
        delivery_zone_name=quotation.delivery_zone.name if quotation.delivery_zone else "",
        contact_name=quotation.contact_name,
        contact_phone=quotation.contact_phone,
        address=quotation.address,
        note=quotation.note,
        subtotal_xof=quotation.subtotal_xof,
        delivery_fee_xof=quotation.delivery_fee_xof,
        total_xof=quotation.total_xof,
        estimated_days_max=quotation.estimated_days_max,
        pricing_snapshot={**quotation.pricing_snapshot, "quotation": quotation.number},
    )
    OrderItem.objects.bulk_create(
        OrderItem(
            order=order,
            product=line.product,
            variant=line.variant,
            product_name=line.product_name,
            variant_label=line.variant_label,
            unit_price_xof=line.unit_price_xof,
            quantity=line.quantity,
            pricing_detail={**line.pricing_detail, "quotation": quotation.number},
        )
        for line in lines
    )
    OrderStatusLog.objects.create(
        order=order, to_status=order.status, changed_by=client, note=quotation.number
    )
    quotation.status, quotation.order = Q.ACCEPTED, order
    quotation.save(update_fields=["status", "order", "updated_at"])
    journal.record(
        journal.Action.QUOTATION,
        actor=client,
        obj=quotation,
        changes={"status": [Q.SENT, Q.ACCEPTED], "order": [None, order.number]},
    )
    return order


@transaction.atomic
def cancel(quotation, by, reason=""):
    quotation = _lock(quotation)
    if quotation.status not in (Q.REQUESTED, Q.SENT):
        raise QuotationError(f"Devis {quotation.get_status_display().lower()} : il ne peut plus être annulé.")
    previous = quotation.status
    quotation.status, quotation.cancel_reason = Q.CANCELLED, reason[:255]
    quotation.save(update_fields=["status", "cancel_reason", "updated_at"])
    journal.record(
        journal.Action.QUOTATION,
        actor=by,
        obj=quotation,
        changes={"status": [previous, Q.CANCELLED]},
        note=reason,
    )
    return quotation


def _expire(quotation):
    quotation.status = Q.EXPIRED


def expire_quotations(now=None) -> int:
    """RG-DEV-04 : un devis envoyé expire à la fin de sa validité (tâche planifiée)."""
    count = 0
    for pk in Quotation.objects.filter(status=Q.SENT, expires_at__lte=now or timezone.now()).values_list(
        "pk", flat=True
    ):
        with transaction.atomic():
            quotation = Quotation.objects.select_for_update().get(pk=pk)
            if quotation.status != Q.SENT:
                continue
            _expire(quotation)
            quotation.save(update_fields=["status", "updated_at"])
            journal.record(journal.Action.QUOTATION, obj=quotation, changes={"status": [Q.SENT, Q.EXPIRED]})
            count += 1
    return count
