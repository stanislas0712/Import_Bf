"""Paiements : seule porte d'entrée pour encaisser, valider et rembourser.

Règles :
- un paiement n'est validé qu'après vérification auprès de l'agrégateur, avec
  contrôle de la devise, du montant et de la référence ;
- chaque validation verrouille le paiement puis la commande (select_for_update) :
  une notification rejouée ou simultanée ne crédite jamais deux fois ;
- tout mouvement d'argent écrit une ligne comptable immuable (LedgerEntry) : le reste à
  payer se calcule depuis ces lignes, jamais depuis le statut de la commande ;
- les statuts de paiement ne changent que par set_status, ceux de commande par
  commandes.services.change_status.
"""

import logging
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.commandes import services as orders
from apps.commandes.models import Order
from apps.comptes.models import User
from apps.journal import services as journal

from . import alerts, providers
from .models import Credit, LedgerEntry, Payment

logger = logging.getLogger(__name__)

OS = Order.Status
K = Payment.Kind
PS = Payment.Status
L = LedgerEntry.Kind

# Paiement unique : statut de commande où il est attendu, et statut atteint une fois payé.
# Les anciens acomptes et soldes (K.DEPOSIT, K.BALANCE) n'apparaissent plus ici : aucun
# n'est plus créé, et un ancien paiement confirmé tardivement n'avance pas la commande.
EXPECTED_STATUS = {K.ORDER: OS.PENDING_PAYMENT}
PAID_STATUS = {K.ORDER: OS.PAID}
# Statuts où la commande est payée et encore annulable ; « En traitement » seulement tant
# qu'aucune mission n'a confirmé l'achat (voir _bought).
REFUNDABLE_STATUSES = (OS.PAID, OS.PROCESSING, OS.UNAVAILABLE)

# Transitions autorisées. Un statut final ne change plus, sauf :
# - « réussi » vers « remboursé » (en partie ou en totalité) ;
# - « expiré » vers « réussi » ou « montant incohérent » : le client a validé sur son téléphone
#   après le délai, l'agrégateur confirme l'encaissement, cet argent doit être pris en compte.
TRANSITIONS = {
    PS.INITIATED: {PS.PENDING, PS.SUCCEEDED, PS.FAILED, PS.EXPIRED, PS.MISMATCH},
    PS.PENDING: {PS.PENDING, PS.SUCCEEDED, PS.FAILED, PS.EXPIRED, PS.MISMATCH},
    PS.EXPIRED: {PS.SUCCEEDED, PS.MISMATCH},
    PS.SUCCEEDED: {PS.PARTLY_REFUNDED, PS.REFUNDED},
    PS.PARTLY_REFUNDED: {PS.PARTLY_REFUNDED, PS.REFUNDED},
    PS.FAILED: set(),
    PS.MISMATCH: set(),
    PS.REFUNDED: set(),
}


class PaymentError(Exception):
    pass


def set_status(payment: Payment, to_status, **fields) -> Payment:
    """Seul point où le statut d'un paiement change. À appeler sous verrou du paiement."""
    if to_status not in TRANSITIONS[PS(payment.status)]:
        raise PaymentError(f"Paiement {payment.reference} : passage {payment.status} → {to_status} interdit.")
    payment.status = to_status
    for name, value in fields.items():
        setattr(payment, name, value)
    payment.save()
    return payment


def round_up_5(amount: int) -> int:
    """Les agrégateurs n'acceptent que des montants multiples de 5 FCFA."""
    return -(-amount // 5) * 5


def kind_for(order: Order):
    for kind, status in EXPECTED_STATUS.items():
        if order.status == status:
            return kind
    return None


# --- Écritures comptables ------------------------------------------------------------


def _write(order, kind, amount, *, step="", payment=None, note="", by=None):
    if amount:
        LedgerEntry.objects.create(
            order=order,
            kind=kind,
            step=step,
            amount_xof=amount,
            payment=payment,
            note=note[:255],
            created_by=by if getattr(by, "is_authenticated", False) else None,
        )


def credit_used(order: Order, kind) -> int:
    """Avoir net utilisé pour une étape (utilisations moins avoirs rendus)."""
    return LedgerEntry.total(order, step=kind, kind__in=(L.CREDIT_USE, L.CREDIT_RETURN))


def paid_for(order: Order, kind) -> int:
    """Ce qui a été réglé pour une étape : Mobile Money, encaissement manuel, avoir."""
    return LedgerEntry.total(order, step=kind)


def held(order: Order) -> int:
    """Argent du client détenu pour la commande (encaissé, moins rendu ou converti en avoir)."""
    return LedgerEntry.total(order)


def due_amount(order: Order, kind) -> int:
    """Reste à payer : le total de la commande, moins ce qui est déjà réglé."""
    base = order.total_xof if kind == K.ORDER else 0
    return max(0, base - paid_for(order, kind))


def _grant_credit(order, amount, reason, *, payment=None, by=None):
    """L'argent quitte la commande pour devenir un avoir du client."""
    Credit.objects.create(
        client=order.client,
        amount_xof=amount,
        reason=reason[:255],
        order=order,
        payment=payment,
        created_by=by,
    )
    _write(order, L.TO_CREDIT, -amount, payment=payment, note=reason, by=by)


def is_allowed_redirect(url: str) -> bool:
    parts = urlsplit(url)
    if not parts.scheme and not parts.netloc:
        return url.startswith("/") and not url.startswith("//")
    return parts.scheme == "https" and parts.hostname in settings.PAYMENT_REDIRECT_HOSTS


# --- Initialisation ------------------------------------------------------------------


def start_payment(order: Order, *, operator, by, urls_for):
    """Crée (ou reprend) le paiement de l'étape en cours.

    Renvoie (paiement ou None, adresse où envoyer le client). Le montant vient toujours de
    la commande figée, jamais du navigateur. `urls_for(payment)` donne les adresses absolues
    de notification et de retour. L'appel à l'agrégateur se fait hors transaction : un échec
    reste enregistré et aucun verrou n'est tenu pendant l'attente du réseau. Il n'est jamais
    relancé automatiquement (risque de double débit) : en cas de doute, la réconciliation
    interroge l'agrégateur avec la même référence.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        kind = kind_for(order)
        if kind is None:
            raise PaymentError("Rien à payer pour cette commande pour l’instant.")

        # Double clic, deux onglets, onglet de l'agrégateur fermé : on reprend la tentative.
        active = order.payments.filter(kind=kind, status__in=Payment.ACTIVE).first()
        if active is not None:
            if active.checkout_url:
                return active, active.checkout_url
            raise PaymentError("Un paiement est déjà en cours pour cette commande. Patientez un instant.")

        since = timezone.now() - timedelta(hours=1)
        if order.payments.filter(created_at__gte=since).count() >= settings.PAYMENT_MAX_ATTEMPTS_PER_HOUR:
            raise PaymentError(
                "Trop de tentatives de paiement pour cette commande. Réessayez dans une heure."
            )

        if operator not in Payment.Operator.values:
            operator = Payment.Operator.OTHER

        # Avoir disponible : utilisé en priorité. Le compte est verrouillé pour qu'un avoir
        # ne serve jamais deux fois.
        User.objects.select_for_update().filter(pk=order.client_id).first()
        due = due_amount(order, kind)
        use = min(Credit.balance(order.client), due)
        if use > 0:
            label = "la commande"
            Credit.objects.create(
                client=order.client,
                amount_xof=-use,
                step=kind,
                reason=f"Utilisé pour {label}",
                order=order,
                created_by=by,
            )
            _write(order, L.CREDIT_USE, use, step=kind, note=f"Avoir utilisé pour {label}", by=by)
            due -= use
        if due == 0:
            orders.change_status(order, PAID_STATUS[kind], by=by, note="Payé avec l’avoir du client")
            journal.record(journal.Action.PAYMENT, actor=by, obj=order, changes={"avoir_utilise": use})
            return None, None

        provider = providers.get_provider()
        payment = Payment.objects.create(
            order=order,
            kind=kind,
            amount_xof=round_up_5(due),
            operator=operator,
            provider=provider.name,
            created_by=by,
        )

    try:
        url = provider.initiate(payment, urls_for(payment))
        if not is_allowed_redirect(url):
            logger.error(
                "Adresse de paiement refusée pour %s : %s", payment.reference, urlsplit(url).hostname
            )
            raise providers.ProviderError("Adresse de paiement non autorisée")
    except providers.ProviderError as exc:
        logger.warning("Initialisation du paiement %s impossible : %s", payment.reference, exc)
        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(pk=payment.pk)
            set_status(payment, PS.FAILED, failure_reason=str(exc)[:255])
            _release_credit(payment)
        raise PaymentError("Le service de paiement ne répond pas. Réessayez dans un instant.") from exc

    # initiate() a noté la réponse et le jeton de l'agrégateur sur l'objet en mémoire.
    raw, token = payment.raw_response, payment.provider_reference
    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment.pk)
        if payment.status == PS.INITIATED:  # la notification a pu arriver entre-temps
            set_status(
                payment,
                PS.PENDING,
                checkout_url=url[:500],
                raw_response={**raw, **payment.raw_response},
                provider_reference=payment.provider_reference or token,
            )
    journal.record(
        journal.Action.PAYMENT,
        actor=by,
        obj=payment,
        changes={"status": [None, PS.PENDING], "montant": payment.amount_xof, "avoir_utilise": use},
    )
    return payment, url


def _release_credit(payment: Payment):
    """Rend l'avoir réservé pour l'étape si plus aucun paiement de cette étape n'est en cours."""
    order = payment.order
    running = order.payments.filter(kind=payment.kind, status__in=Payment.ACTIVE).exclude(pk=payment.pk)
    if running.exists() or order.status != EXPECTED_STATUS.get(payment.kind):
        return
    _restore_credit(order, payment.kind, "Avoir rétabli (paiement non abouti)", payment=payment)


def _restore_credit(order: Order, kind, reason: str, *, payment=None, by=None):
    """Rend au client l'avoir utilisé pour une étape."""
    used = credit_used(order, kind)
    if used > 0:
        Credit.objects.create(
            client=order.client,
            amount_xof=used,
            step=kind,
            reason=reason,
            order=order,
            payment=payment,
            created_by=by,
        )
        _write(order, L.CREDIT_RETURN, -used, step=kind, payment=payment, note=reason, by=by)


# --- Confirmation (notification, réconciliation, page de retour) ---------------------


def confirm_payment(reference: str, *, source: str) -> Payment:
    """Vérifie un paiement auprès de l'agrégateur et en tire les conséquences.

    Appelée par la notification de l'agrégateur, la réconciliation et la page de retour.
    Sans effet sur un paiement déjà terminé (idempotence), sauf « expiré » : le client a pu
    valider sur son téléphone après le délai, et cet argent doit être pris en compte.
    """
    with transaction.atomic():
        payment = Payment.objects.select_for_update().select_related("order").get(reference=reference)
        expired = payment.status == PS.EXPIRED
        if (payment.is_final and not expired) or payment.kind == K.REFUND:
            return payment
        result = providers.get_provider(payment.provider).check(payment)
        if expired and result.status != providers.ACCEPTED:
            return payment
        payment.check_count += 1
        payment.raw_response = {**payment.raw_response, "check": result.raw}
        before = payment.status

        if result.status == providers.PENDING:
            return set_status(payment, PS.PENDING)

        if result.status == providers.REFUSED:
            set_status(payment, PS.FAILED, failure_reason=(result.message or "Paiement refusé")[:255])
            _release_credit(payment)
            journal.record(
                journal.Action.PAYMENT, obj=payment, changes={"status": [before, PS.FAILED]}, note=source
            )
            return payment

        if result.currency != "XOF" or result.amount_xof != payment.amount_xof:
            # Jamais validé automatiquement : l'agence vérifie et rembourse ou complète.
            set_status(
                payment,
                PS.MISMATCH,
                confirmed_amount_xof=result.amount_xof
                if result.amount_xof and result.amount_xof > 0
                else None,
                failure_reason=(
                    f"Reçu {result.amount_xof} {result.currency or '?'}, attendu {payment.amount_xof} XOF"
                )[:255],
            )
            alerts.raise_alert(
                alerts.Kind.MISMATCH,
                f"{payment.reference} : reçu {result.amount_xof} {result.currency or '?'}, "
                f"attendu {payment.amount_xof} XOF ({source})",
                payment=payment,
            )
            journal.record(
                journal.Action.PAYMENT,
                obj=payment,
                changes={"status": [before, PS.MISMATCH], "montant_recu": result.amount_xof},
                note=f"Montant incohérent ({source})",
            )
            return payment

        order = Order.objects.select_for_update().get(pk=payment.order_id)
        # Paiement tardif : l'avoir déduit du montant a été rendu à l'expiration, le montant
        # peut donc ne plus couvrir toute l'étape.
        covers = payment.amount_xof >= due_amount(order, payment.kind) if expired else True
        applies = order.status == EXPECTED_STATUS.get(payment.kind) and covers
        set_status(
            payment,
            PS.SUCCEEDED,
            credited=not applies,
            confirmed_amount_xof=result.amount_xof,
            failure_reason="",
            paid_at=timezone.now(),
            operator=result.operator or payment.operator,
            provider_reference=result.provider_reference or payment.provider_reference,
        )
        if applies:
            _write(order, L.COLLECTION, payment.amount_xof, step=payment.kind, payment=payment, note=source)
            orders.change_status(order, PAID_STATUS[payment.kind], note=f"Paiement {payment.reference}")
            note = source
        else:
            # Étape déjà réglée (double paiement), commande annulée ou montant devenu insuffisant :
            # l'argent n'est jamais perdu, il devient un avoir du client.
            _write(order, L.COLLECTION, payment.amount_xof, payment=payment, note=source)
            _grant_credit(
                order, payment.amount_xof, f"Paiement {payment.reference} converti en avoir", payment=payment
            )
            note = f"{source} · converti en avoir"
        journal.record(
            journal.Action.PAYMENT,
            obj=payment,
            changes={"status": [before, PS.SUCCEEDED], "montant": payment.amount_xof},
            note=note,
        )
        return payment


def reconcile(now=None) -> dict:
    """Interroge l'agrégateur pour les paiements restés en attente ; expire les plus vieux."""
    now = now or timezone.now()
    expiry = now - timedelta(minutes=settings.PAYMENT_EXPIRY_MINUTES)
    stats = {"checked": 0, "expired": 0, "errors": 0}
    waiting = Payment.objects.filter(
        status__in=Payment.ACTIVE, created_at__lt=now - timedelta(minutes=2)
    ).exclude(kind=K.REFUND)
    for reference, created_at in waiting.values_list("reference", "created_at"):
        try:
            payment = confirm_payment(reference, source="réconciliation")
            stats["checked"] += 1
        except Exception as exc:  # un paiement en erreur ne bloque pas les autres
            logger.warning("Réconciliation du paiement %s impossible : %s", reference, exc.__class__.__name__)
            stats["errors"] += 1
            payment = Payment.objects.get(reference=reference)
        if not payment.is_final and created_at < expiry:
            with transaction.atomic():
                payment = Payment.objects.select_for_update().get(pk=payment.pk)
                if not payment.is_final:
                    set_status(payment, PS.EXPIRED, failure_reason="Délai de paiement dépassé")
                    _release_credit(payment)
                    stats["expired"] += 1
    if stats["errors"]:
        alerts.raise_alert(
            alerts.Kind.PROVIDER_DOWN,
            f"Réconciliation : {stats['errors']} paiement(s) non vérifiés auprès de l’agrégateur.",
            dedupe=True,
        )
    return stats


def daily_check(now=None) -> dict:
    """Rapprochement quotidien : nos paiements réussis comparés à ce que dit l'agrégateur.

    Pour chaque paiement réussi des derniers jours :
    - l'agrégateur doit toujours le confirmer, au même montant et en XOF ;
    - l'écriture comptable d'encaissement doit exister ;
    - la commande doit avoir quitté le statut où ce paiement était attendu.
    Chaque écart crée une alerte au tableau de bord.
    """
    now = now or timezone.now()
    since = now - timedelta(days=settings.PAYMENT_RECONCILIATION_DAYS)
    stats = {"checked": 0, "alerts": 0, "errors": 0}
    succeeded = (
        Payment.objects.filter(status=PS.SUCCEEDED, paid_at__gte=since)
        .exclude(kind=K.REFUND)
        .exclude(provider="manual")
        .select_related("order")
    )
    for payment in succeeded:
        problems = []
        try:
            result = providers.get_provider(payment.provider).check(payment)
        except Exception as exc:  # un paiement en erreur ne bloque pas les autres
            logger.warning("Rapprochement de %s impossible : %s", payment.reference, exc.__class__.__name__)
            stats["errors"] += 1
        else:
            stats["checked"] += 1
            if result.status != providers.ACCEPTED:
                problems.append(f"l’agrégateur ne le confirme plus ({result.status})")
            elif result.amount_xof != payment.amount_xof or result.currency != "XOF":
                problems.append(f"l’agrégateur indique {result.amount_xof} {result.currency}")
        if not LedgerEntry.objects.filter(payment=payment, kind=L.COLLECTION).exists():
            problems.append("aucune écriture d’encaissement")
        if not payment.credited and payment.order.status == EXPECTED_STATUS.get(payment.kind):
            alerts.raise_alert(
                alerts.Kind.ORDER_NOT_UPDATED,
                f"{payment.reference} réussi mais commande {payment.order.number} "
                f"toujours « {payment.order.get_status_display()} ».",
                payment=payment,
            )
            stats["alerts"] += 1
        if problems:
            alerts.raise_alert(
                alerts.Kind.RECONCILIATION, f"{payment.reference} : " + " ; ".join(problems), payment=payment
            )
            stats["alerts"] += 1
    if stats["errors"]:
        alerts.raise_alert(
            alerts.Kind.PROVIDER_DOWN,
            f"Rapprochement : {stats['errors']} paiement(s) non vérifiés auprès de l’agrégateur.",
            dedupe=True,
        )
    logger.info("Rapprochement quotidien : %s", stats)
    return stats


# --- Annulations et remboursements ----------------------------------------------------


@transaction.atomic
def cancel_unpaid(order: Order, *, by=None) -> Order:
    """Annule une commande pas encore payée et rend l'avoir réservé pour elle.

    Un paiement encore en cours n'est pas perdu : s'il aboutit, il devient un avoir.
    """
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status in REFUNDABLE_STATUSES:
        raise PaymentError("déjà payée, utilisez « Annuler et rembourser ».")
    orders.change_status(order, OS.CANCELLED, by=by)
    _restore_credit(order, K.ORDER, "Avoir rétabli (commande annulée)", by=by)
    return order


def _bought(order) -> bool:
    """« En traitement » couvre l'achat en Chine (E3) : un achat confirmé ferme l'annulation simple."""
    from apps.achats.models import MissionAllocation
    from apps.achats.services import BOUGHT

    return MissionAllocation.objects.filter(
        order_item__order=order, mission_line__mission__status__in=BOUGHT
    ).exists()


@transaction.atomic
def give_back(order: Order, amount: int, *, mode: str, reason: str, proof: str = "", by=None):
    """Rend `amount` au client (avoir ou Mobile Money hors plateforme), sous verrou de la
    commande tenu par l'appelant. Met à jour le statut des paiements encaissés.
    Renvoie le paiement de remboursement (Mobile Money) ou None (avoir)."""
    refund = None
    if mode == "credit":
        _grant_credit(order, amount, f"Remboursement : {reason}", by=by)
    else:
        refund = Payment.objects.create(
            order=order,
            kind=K.REFUND,
            amount_xof=amount,
            provider="manual",
            provider_reference=proof.strip()[:100],
            status=PS.SUCCEEDED,
            paid_at=timezone.now(),
            failure_reason=reason[:255],
            created_by=by,
        )
        _write(order, L.REFUND, -amount, payment=refund, note=f"{reason} · {proof.strip()}", by=by)
    left = held(order)
    paid = (
        order.payments.select_for_update()
        .filter(status__in=(PS.SUCCEEDED, PS.PARTLY_REFUNDED), credited=False)
        .exclude(kind=K.REFUND)
    )
    for payment in paid:
        set_status(payment, PS.REFUNDED if left <= 0 else PS.PARTLY_REFUNDED)
    return refund


def cancel_and_refund(order: Order, *, by, mode: str, reason: str, proof: str = "", request=None) -> int:
    """Annule une commande avant l'achat en Chine et rend tout ce que le client a payé.

    La commande passe « En remboursement », puis « Remboursée » dès que tout est rendu (au
    besoin après la validation d'une seconde personne). Chaque remboursement exécuté émet une
    facture d'avoir.

    mode « credit » : avoir utilisable sur une prochaine commande.
    mode « manual » : remboursement fait hors plateforme (Mobile Money), tracé avec sa preuve.
    Au-delà du seuil de double validation, la commande est annulée et le remboursement
    attend la validation d'une autre personne. Renvoie le montant rendu ou à rendre.
    """
    from . import operations

    operations._allowed(by)
    reason = (reason or "").strip()
    if not reason:
        raise PaymentError("Indiquez le motif du remboursement.")
    if mode not in ("credit", "manual"):
        raise PaymentError("Mode de remboursement inconnu.")
    if mode == "manual" and not proof.strip():
        raise PaymentError("Indiquez la référence du remboursement Mobile Money (preuve).")
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if order.status not in REFUNDABLE_STATUSES or _bought(order):
            raise PaymentError("Remboursement possible seulement avant l’achat en Chine.")
        amount = operations.refundable(order)
        orders.change_status(order, OS.REFUNDING, by=by, note=f"Annulée, à rembourser : {reason}"[:255])
        if amount <= 0:
            orders.change_status(order, OS.REFUNDED, by=by, note="Rien à rendre")
        else:
            operations.request_refund(
                order,
                amount=amount,
                mode=mode,
                reason=reason,
                proof=proof,
                by=by,
                key=f"annulation-{order.pk}",
                request=request,
            )
    return amount


# --- Expiration des commandes non payées (RG-PAY-04) -----------------------------------

DEFAULT_ORDER_PAYMENT_HOURS = 24


def order_payment_hours() -> int:
    """Délai de paiement d'une commande : un paramètre daté (24 h par défaut)."""
    from apps.backoffice.models import PricingSettings

    current = PricingSettings.current()
    return current.order_payment_hours if current else DEFAULT_ORDER_PAYMENT_HOURS


def expire_unpaid_orders(now=None) -> int:
    """Passe à « Expirée » les commandes en attente de paiement depuis plus du délai.

    L'avoir réservé pour la commande est rendu. Un paiement en cours n'est pas perdu : s'il
    aboutit après l'expiration, confirm_payment le convertit en avoir (RG-PAY-04).
    """
    limit = (now or timezone.now()) - timedelta(hours=order_payment_hours())
    count = 0
    stale = Order.objects.filter(status=OS.PENDING_PAYMENT, created_at__lt=limit).values_list("pk", flat=True)
    for pk in stale:
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=pk)
            if order.status != OS.PENDING_PAYMENT:
                continue  # payée ou annulée entre-temps
            orders.change_status(order, OS.EXPIRED, note=f"Non payée en {order_payment_hours()} h")
            _restore_credit(order, K.ORDER, "Avoir rétabli (commande expirée)")
            count += 1
    return count
