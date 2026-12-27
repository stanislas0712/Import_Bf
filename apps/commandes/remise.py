"""Remise au client contre un code à 6 chiffres (retrait à l'agence ou livraison).

Le code part par SMS dès que la commande arrive au Burkina. Seul son haché est enregistré : l'équipe ne
peut pas le lire, le client doit le donner. Il sert une fois, expire, et se bloque après
MAX_ATTEMPTS essais ; un nouveau code doit alors être envoyé au client.
"""

import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.journal import services as journal
from apps.notifications import services as notifications

from .models import HandoverCode, Order

# Marchandise dédouanée et prête (agence) ou livreur en route : le code de remise est valable.
HANDOVER_STATUSES = (Order.Status.AWAITING_DELIVERY, Order.Status.OUT_FOR_DELIVERY)

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5


class HandoverError(Exception):
    pass


def _hash(order: Order, code: str) -> str:
    message = f"remise:{order.pk}:{code}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def _clean(code) -> str:
    return "".join(ch for ch in str(code or "") if ch.isdigit())


@transaction.atomic
def send_code(order: Order, *, by=None) -> HandoverCode:
    """Crée un code et l'envoie au client. Un code précédent ne fonctionne plus."""
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status not in HANDOVER_STATUSES:
        raise HandoverError("Le code de remise n’est envoyé qu’une fois la commande dédouanée et prête.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    handover, created = HandoverCode.objects.update_or_create(
        order=order,
        defaults={
            "code_hash": _hash(order, code),
            "expires_at": timezone.now() + timedelta(days=settings.HANDOVER_CODE_DAYS),
            "attempts": 0,
        },
    )
    notifications.send_handover_code(order, code)
    if not created:
        journal.record(journal.Action.HANDOVER, actor=by, obj=order, note="Nouveau code de remise envoyé")
    return handover


def confirm(order: Order, code, *, by=None) -> Order:
    """Vérifie le code donné par le client et passe la commande à « remise »."""
    from .services import change_status

    with transaction.atomic():
        # Commande verrouillée : deux saisies simultanées sont comptées l'une après l'autre.
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status not in HANDOVER_STATUSES:
            raise HandoverError("Remise impossible : la commande n’est pas prête ou elle est déjà remise.")
        handover = HandoverCode.objects.filter(order=order).first()
        if handover is None:
            raise HandoverError("Aucun code envoyé pour cette commande : envoyez-en un au client.")
        if handover.is_blocked:
            raise HandoverError("Code bloqué après trop d’essais : envoyez un nouveau code au client.")
        if handover.is_expired:
            raise HandoverError("Code expiré : envoyez un nouveau code au client.")
        handover.attempts += 1
        handover.save(update_fields=["attempts"])
        if hmac.compare_digest(handover.code_hash, _hash(order, _clean(code))):
            return change_status(
                order, Order.Status.DELIVERED, by=by, note="Code de remise vérifié", code_verified=True
            )
        if handover.is_blocked:
            logger.error("Code de remise bloqué après %d essais : %s", MAX_ATTEMPTS, order.number)
            journal.record(journal.Action.HANDOVER, actor=by, obj=order, note="Code bloqué : trop d’essais")
    # Hors de la transaction : l'essai raté reste compté.
    left = MAX_ATTEMPTS - handover.attempts
    if left <= 0:
        raise HandoverError("Code incorrect. Il est maintenant bloqué : envoyez un nouveau code au client.")
    raise HandoverError(f"Code incorrect. Il reste {left} essai{'s' if left > 1 else ''}.")
