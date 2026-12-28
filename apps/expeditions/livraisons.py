"""Livraisons : une commande se remet en une ou plusieurs fois (RG-CMD-04, RG-LIV-01).

Chaque livraison a son code à 6 chiffres, envoyé par SMS à sa création. Seul son haché est
enregistré : l'équipe ne peut pas le lire, le client doit le donner. Il sert une fois,
expire, et se bloque après 5 essais ; un nouveau code doit alors être envoyé.
La commande passe « Livrée » quand toutes ses pièces attendues sont remises.
"""

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.commandes import services as orders
from apps.commandes.models import Order, OrderItem
from apps.journal import services as journal
from apps.notifications import services as notifications

from .models import MAX_CODE_ATTEMPTS, Delivery, DeliveryItem
from .services import expected, received

DS = Delivery.Status
OS = Order.Status
logger = logging.getLogger(__name__)

TRANSITIONS = {
    DS.PENDING: {DS.IN_PROGRESS, DS.DELIVERED},
    DS.IN_PROGRESS: {DS.DELIVERED, DS.FAILED},
    DS.FAILED: {DS.PENDING, DS.IN_PROGRESS},
    DS.DELIVERED: set(),
}
# Commandes dont une partie au moins peut être remise : en traitement (livraison partielle)
# ou tout reçu.
DELIVERABLE_ORDERS = (OS.PROCESSING, OS.AWAITING_DELIVERY)


class DeliveryError(Exception):
    pass


def _total(queryset) -> int:
    return queryset.aggregate(total=Sum("quantity"))["total"] or 0


def reserved(item: OrderItem) -> int:
    """Pièces déjà prises par une livraison (remise ou à venir)."""
    return _total(DeliveryItem.objects.filter(order_item=item))


def delivered(item: OrderItem) -> int:
    return _total(DeliveryItem.objects.filter(order_item=item, delivery__status=DS.DELIVERED))


def deliverable(item: OrderItem) -> int:
    return max(0, received(item) - reserved(item))


def _hash(delivery: Delivery, code: str) -> str:
    # Même forme que les codes d'avant le lot 6 (par commande) : les codes déjà envoyés restent bons.
    message = f"remise:{delivery.order_id}:{code}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def _clean(code) -> str:
    return "".join(ch for ch in str(code or "") if ch.isdigit())


def _new_code(delivery: Delivery) -> None:
    code = f"{secrets.randbelow(1_000_000):06d}"
    delivery.code_hash = _hash(delivery, code)
    delivery.code_expires_at = timezone.now() + timedelta(days=settings.HANDOVER_CODE_DAYS)
    delivery.code_attempts = 0
    delivery.save(update_fields=["code_hash", "code_expires_at", "code_attempts", "updated_at"])
    notifications.send_delivery_code(delivery, code)


@transaction.atomic
def create_delivery(order, by, quantities: dict | None = None, note="") -> Delivery:
    """Livraison des pièces reçues. Sans `quantities` : tout ce qui peut être remis."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status not in DELIVERABLE_ORDERS:
        raise DeliveryError("Rien à livrer : la commande n'est pas en traitement ni prête.")
    items = {item.pk: item for item in OrderItem.objects.select_for_update().filter(order=order)}
    if quantities is None:
        wanted = {pk: deliverable(item) for pk, item in items.items()}
    else:
        wanted = {}
        for pk, quantity in quantities.items():
            try:
                wanted[int(pk)] = int(quantity or 0)
            except (TypeError, ValueError) as exc:
                raise DeliveryError("Quantité invalide : indiquez un nombre entier.") from exc
    wanted = {pk: qty for pk, qty in wanted.items() if qty}
    if not wanted:
        raise DeliveryError("Aucune pièce reçue à livrer pour cette commande.")
    for pk, quantity in wanted.items():
        if pk not in items:
            raise DeliveryError("Un article n'appartient pas à cette commande.")
        free = deliverable(items[pk])
        if quantity < 0 or quantity > free:
            raise DeliveryError(f"« {items[pk].product_name} » : {free} pièce(s) reçue(s) restent à livrer.")
    delivery = Delivery.objects.create(order=order, created_by=by, note=note.strip()[:255])
    DeliveryItem.objects.bulk_create(
        DeliveryItem(delivery=delivery, order_item=items[pk], quantity=qty) for pk, qty in wanted.items()
    )
    journal.record(journal.Action.DELIVERY, actor=by, obj=order, note=f"Livraison {delivery.number} préparée")
    _new_code(delivery)
    return delivery


def _lock(delivery) -> Delivery:
    return Delivery.objects.select_for_update().select_related("order").get(pk=delivery.pk)


def _set_status(delivery, to_status, by, note=""):
    if to_status not in TRANSITIONS[DS(delivery.status)]:
        raise DeliveryError(
            f"Passage impossible de « {delivery.get_status_display()} » à « {DS(to_status).label} »."
        )
    from_status = delivery.status
    delivery.status = to_status
    if note:
        delivery.note = note[:255]
    delivery.save(update_fields=["status", "note", "delivered_at", "delivered_by", "updated_at"])
    journal.record(
        journal.Action.DELIVERY,
        actor=by,
        obj=delivery.order,
        changes={delivery.number: [from_status, to_status]},
        note=note,
    )
    return delivery


@transaction.atomic
def start(delivery, by):
    """Le livreur part (livraison à domicile)."""
    return _set_status(_lock(delivery), DS.IN_PROGRESS, by)


@transaction.atomic
def fail(delivery, by, note):
    if not str(note or "").strip():
        raise DeliveryError("Indiquez pourquoi la livraison a échoué (absent, adresse introuvable…).")
    return _set_status(_lock(delivery), DS.FAILED, by, note.strip())


@transaction.atomic
def replan(delivery, by):
    """Livraison manquée : de nouveau en attente, le code reste valable."""
    return _set_status(_lock(delivery), DS.PENDING, by)


@transaction.atomic
def resend_code(delivery, by):
    delivery = _lock(delivery)
    if delivery.status == DS.DELIVERED:
        raise DeliveryError("Livraison déjà remise : pas de nouveau code.")
    _new_code(delivery)
    journal.record(
        journal.Action.HANDOVER, actor=by, obj=delivery.order, note=f"Nouveau code : {delivery.number}"
    )
    return delivery


def is_fully_delivered(order) -> bool:
    items = list(order.items.all())
    return any(expected(i) for i in items) and all(delivered(i) >= expected(i) for i in items)


def confirm(delivery, code, by) -> Delivery:
    """Vérifie le code donné par le client et remet la livraison (RG-LIV-01)."""
    with transaction.atomic():
        # Verrou : deux saisies simultanées sont comptées l'une après l'autre.
        delivery = _lock(delivery)
        if delivery.status not in (DS.PENDING, DS.IN_PROGRESS):
            raise DeliveryError("Remise impossible : cette livraison est déjà remise ou à replanifier.")
        if delivery.code_blocked:
            raise DeliveryError("Code bloqué après trop d'essais : envoyez un nouveau code au client.")
        if delivery.code_expired:
            raise DeliveryError("Code expiré : envoyez un nouveau code au client.")
        delivery.code_attempts += 1
        delivery.save(update_fields=["code_attempts"])
        if hmac.compare_digest(delivery.code_hash, _hash(delivery, _clean(code))):
            delivery.delivered_at, delivery.delivered_by = timezone.now(), by
            _set_status(delivery, DS.DELIVERED, by, "Code de remise vérifié")
            order = Order.objects.select_for_update().get(pk=delivery.order_id)
            if order.status == OS.AWAITING_DELIVERY and is_fully_delivered(order):
                orders.change_status(
                    order, OS.DELIVERED, by=by, note=f"Livraison {delivery.number}", code_verified=True
                )
            return delivery
        if delivery.code_blocked:
            logger.error("Code de remise bloqué après %d essais : %s", MAX_CODE_ATTEMPTS, delivery.number)
            journal.record(
                journal.Action.HANDOVER, actor=by, obj=delivery.order, note=f"Code bloqué : {delivery.number}"
            )
    # Hors de la transaction : l'essai raté reste compté.
    left = MAX_CODE_ATTEMPTS - delivery.code_attempts
    if left <= 0:
        raise DeliveryError("Code incorrect. Il est maintenant bloqué : envoyez un nouveau code au client.")
    raise DeliveryError(f"Code incorrect. Il reste {left} essai{'s' if left > 1 else ''}.")
