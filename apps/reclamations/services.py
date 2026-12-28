"""Dossiers liés à une ligne : réclamations et ruptures (cahier v2, § 6 et § 7, lot 8).

Ni l'un ni l'autre n'est un statut de commande. Les remboursements et avoirs qu'ils produisent
passent par apps.paiements.operations : demandés par une personne, validés par une autre
(RG-ACC-04), plafonnés à ce qui a été payé pour la ligne et pour la commande (RG-REM-01).
Un avoir suppose l'accord du client (RG-REM-02) : son choix dans le dossier de rupture, ou son
souhait dans la réclamation.
"""

from datetime import timedelta

from django.db import transaction
from django.db.models import Max, Q, Sum
from django.urls import reverse
from django.utils import timezone

from apps.achats.models import StockoutCase
from apps.commandes import services as orders
from apps.commandes.models import Order, OrderItem
from apps.expeditions import livraisons
from apps.expeditions.models import Delivery, DeliveryItem
from apps.journal import services as journal
from apps.notifications import services as notifications
from apps.paiements import operations
from apps.paiements.models import ManualOperation
from apps.paiements.services import PaymentError

from .models import Claim, ClaimPhoto, Review

C = Claim
OS = Order.Status
MAX_PHOTOS = 5
MAX_PHOTO_BYTES = 8 * 1024 * 1024
DEFAULT_CLAIM_DAYS = 7


class ClaimError(Exception):
    pass


def claim_days() -> int:
    """Délai de réclamation après la remise : un paramètre daté (7 jours par défaut, RG-CMD-05)."""
    from apps.backoffice.models import PricingSettings

    current = PricingSettings.current()
    return current.claim_days if current else DEFAULT_CLAIM_DAYS


# --- Réclamations ------------------------------------------------------------------------------


def last_handover(item: OrderItem):
    return DeliveryItem.objects.filter(order_item=item, delivery__status=Delivery.Status.DELIVERED).aggregate(
        at=Max("delivery__delivered_at")
    )["at"]


def claimed(item: OrderItem) -> int:
    """Pièces déjà en réclamation (hors réclamations refusées)."""
    return item.claims.exclude(status=C.Status.REJECTED).aggregate(n=Sum("quantity"))["n"] or 0


def claimable(item: OrderItem, now=None) -> int:
    """Pièces que le client peut encore signaler : remises, dans le délai, pas déjà réclamées."""
    if item.order.status == OS.COMPLETED:
        return 0
    at = last_handover(item)
    if at is None or (now or timezone.now()) > at + timedelta(days=claim_days()):
        return 0
    return max(0, livraisons.delivered(item) - claimed(item))


def deadline(item: OrderItem):
    at = last_handover(item)
    return at + timedelta(days=claim_days()) if at else None


def _check_photos(photos):
    if not photos:
        raise ClaimError("Ajoutez au moins une photo de l’article : elle sert de preuve.")
    if len(photos) > MAX_PHOTOS:
        raise ClaimError(f"{MAX_PHOTOS} photos au plus.")
    for photo in photos:
        extension = photo.name.rsplit(".", 1)[-1].lower() if "." in photo.name else ""
        if extension not in ("jpg", "jpeg", "png", "webp"):
            raise ClaimError("Photos en JPG, PNG ou WebP seulement.")
        if photo.size > MAX_PHOTO_BYTES:
            raise ClaimError("Photo trop lourde : 8 Mo au plus par photo.")


@transaction.atomic
def open_claim(client, item: OrderItem, *, kind, quantity, description, wish, photos) -> Claim:
    order = Order.objects.select_for_update().get(pk=item.order_id)
    if order.client_id != client.pk:
        raise ClaimError("Cette commande n’est pas la vôtre.")
    if kind not in C.Kind.values:
        raise ClaimError("Choisissez le problème : manquant, abîmé ou non conforme.")
    if wish not in C.Wish.values:
        raise ClaimError("Dites ce que vous souhaitez : remplacement, avoir ou remboursement.")
    description = (description or "").strip()
    if len(description) < 10:
        raise ClaimError("Décrivez le problème en une phrase au moins (10 caractères).")
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        quantity = 0
    available = claimable(item)
    if available <= 0:
        raise ClaimError(
            f"Réclamation impossible : elle se fait dans les {claim_days()} jours après la remise, "
            "sur des articles reçus et pas déjà signalés."
        )
    if not 1 <= quantity <= available:
        raise ClaimError(f"Indiquez une quantité entre 1 et {available}.")
    _check_photos(photos)
    claim = Claim.objects.create(
        order_item=item,
        client=client,
        kind=kind,
        quantity=quantity,
        description=description[:1000],
        wish=wish,
    )
    for photo in photos:
        ClaimPhoto.objects.create(claim=claim, file=photo)
    journal.record(
        journal.Action.CLAIM,
        actor=client,
        obj=order,
        changes={"reclamation": claim.number, "quantite": quantity, "souhait": wish},
        note=f"Réclamation ouverte : {claim.get_kind_display()}",
    )
    notifications.email_team(
        f"Réclamation {claim.number} sur la commande {order.number}",
        f"{claim.get_kind_display()} : {quantity} × {item.product_name}.\n"
        f"Souhait du client : {claim.get_wish_display()}.\n\n{reverse('company:claim', args=[claim.number])}",
        permission="claims.change_claim",
    )
    return claim


def _need(user, perm):
    if user is None or not user.is_active or not user.has_perm(perm):
        raise ClaimError("Vous n’avez pas le droit de traiter les réclamations.")


def _request_money(claim, by, *, proof="", key=""):
    """Demande le remboursement ou l'avoir retenu ; une autre personne le validera."""
    item = claim.order_item
    mode = ManualOperation.Mode.CREDIT if claim.remedy == C.Wish.CREDIT else ManualOperation.Mode.MOBILE_MONEY
    try:
        op = operations.request_refund(
            item.order,
            amount=claim.amount_xof,
            mode=mode,
            reason=f"Réclamation {claim.number} : {claim.get_kind_display().lower()}",
            proof=proof,
            by=by,
            key=key or f"reclamation-{claim.pk}-{timezone.now():%Y%m%d%H%M%S%f}",
            order_item=item,
        )
    except PaymentError as exc:
        raise ClaimError(str(exc)) from exc
    claim.operation = op
    claim.save(update_fields=["operation"])
    return op


@transaction.atomic
def decide(claim, by, *, accept: bool, remedy="", amount=None, note="", proof="", key="") -> Claim:
    """Accepte (avec une solution) ou refuse une réclamation ouverte."""
    _need(by, "claims.change_claim")
    claim = Claim.objects.select_for_update().select_related("order_item__order").get(pk=claim.pk)
    if claim.status != C.Status.OPEN:
        raise ClaimError("Cette réclamation a déjà reçu une réponse.")
    note = (note or "").strip()
    if not accept:
        if not note:
            raise ClaimError("Expliquez au client pourquoi la réclamation est refusée.")
        claim.status = C.Status.REJECTED
    else:
        if remedy not in C.Wish.values:
            raise ClaimError("Choisissez la solution : remplacement, avoir ou remboursement.")
        if remedy == C.Wish.CREDIT and claim.wish != C.Wish.CREDIT:
            raise ClaimError("Un avoir demande l’accord du client : il a demandé autre chose (RG-REM-02).")
        claim.remedy = remedy
        if remedy != C.Wish.REPLACEMENT:
            try:
                claim.amount_xof = int(str(amount).replace(" ", "").replace(" ", ""))
            except (TypeError, ValueError):
                raise ClaimError("Indiquez le montant en FCFA entiers, par exemple 3000.") from None
            if claim.amount_xof <= 0:
                raise ClaimError("Indiquez un montant supérieur à 0.")
            if claim.amount_xof > operations.line_refundable(claim.order_item):
                raise ClaimError(
                    "Montant supérieur à ce qui a été payé pour cette ligne et pas encore rendu "
                    f"({operations.line_refundable(claim.order_item)} FCFA, RG-REM-01)."
                )
        claim.status = C.Status.ACCEPTED
    claim.decision_note, claim.decided_by, claim.decided_at = note[:500], by, timezone.now()
    claim.save()
    if claim.status == C.Status.ACCEPTED and claim.remedy != C.Wish.REPLACEMENT:
        _need(by, operations.PERMISSION)
        _request_money(claim, by, proof=proof, key=key)
    journal.record(
        journal.Action.CLAIM,
        actor=by,
        obj=claim.order_item.order,
        changes={"reclamation": claim.number, "statut": claim.status, "solution": claim.remedy},
        note=f"Réclamation {claim.number} {claim.get_status_display().lower()}",
    )
    if claim.status == C.Status.REJECTED:
        text = f"Réclamation {claim.number} refusée : {claim.decision_note}"
    elif claim.remedy == C.Wish.REPLACEMENT:
        text = f"Réclamation {claim.number} acceptée : l'article vous sera remplacé."
    else:
        how = "en avoir" if claim.remedy == C.Wish.CREDIT else "remboursés"
        text = (
            f"Réclamation {claim.number} acceptée : {claim.amount_xof} FCFA {how}, "
            "dès la validation par une deuxième personne."
        )
    notifications.order_inbox(claim.order_item.order, "Réponse à votre réclamation", text)
    return claim


@transaction.atomic
def request_again(claim, by, *, proof="", key="") -> ManualOperation:
    """Nouvelle demande après le rejet de la précédente par la personne qui valide."""
    _need(by, "claims.change_claim")
    _need(by, operations.PERMISSION)
    claim = Claim.objects.select_for_update().get(pk=claim.pk)
    if claim.status != C.Status.ACCEPTED or claim.remedy == C.Wish.REPLACEMENT or claim.operation_id:
        raise ClaimError("Rien à demander pour cette réclamation.")
    return _request_money(claim, by, proof=proof, key=key)


@transaction.atomic
def replacement_done(claim, by, note="") -> Claim:
    _need(by, "claims.change_claim")
    claim = Claim.objects.select_for_update().get(pk=claim.pk)
    if claim.status != C.Status.ACCEPTED or claim.remedy != C.Wish.REPLACEMENT:
        raise ClaimError("Seul un remplacement accepté se clôt ainsi.")
    claim.status, claim.resolved_at = C.Status.RESOLVED, timezone.now()
    claim.save(update_fields=["status", "resolved_at"])
    journal.record(
        journal.Action.CLAIM,
        actor=by,
        obj=claim.order_item.order,
        changes={"reclamation": claim.number},
        note=f"Remplacement remis : {note}"[:255],
    )
    return claim


# --- Ruptures (RG-MIS-04, réglées au lot 8) -----------------------------------------------------


@transaction.atomic
def choose(case: StockoutCase, client, choice) -> StockoutCase:
    """Le client choisit remboursement ou avoir (RG-REM-02 : ce choix vaut accord pour l'avoir)."""
    case = StockoutCase.objects.select_for_update().select_related("order_item__order").get(pk=case.pk)
    if case.order_item.order.client_id != client.pk:
        raise ClaimError("Cette commande n’est pas la vôtre.")
    if choice not in StockoutCase.Choice.values:
        raise ClaimError("Choisissez un remboursement ou un avoir.")
    if case.status != StockoutCase.Status.OPEN or case.operation_id:
        raise ClaimError("Ce dossier est déjà en cours de règlement : votre choix ne peut plus changer.")
    case.choice, case.chosen_at = choice, timezone.now()
    case.save(update_fields=["choice", "chosen_at"])
    journal.record(
        journal.Action.CLAIM,
        actor=client,
        obj=case.order_item.order,
        changes={"rupture": case.pk, "choix": choice},
        note=f"Rupture : le client choisit {case.get_choice_display().lower()}",
    )
    notifications.email_team(
        f"Rupture à régler : commande {case.order_item.order.number}",
        f"Le client choisit : {case.get_choice_display()} ({case.amount_xof} FCFA).",
        permission=operations.PERMISSION,
    )
    return case


@transaction.atomic
def request_stockout(case: StockoutCase, by, *, proof="", key="") -> ManualOperation:
    """L'équipe demande le remboursement ou l'avoir choisi par le client."""
    case = StockoutCase.objects.select_for_update().select_related("order_item__order").get(pk=case.pk)
    if case.status != StockoutCase.Status.OPEN or not case.choice or case.operation_id:
        raise ClaimError("Ce dossier n’attend pas de demande : le client doit d’abord choisir.")
    mode = ManualOperation.Mode.CREDIT if case.choice == "credit" else ManualOperation.Mode.MOBILE_MONEY
    item = case.order_item
    try:
        op = operations.request_refund(
            item.order,
            amount=min(case.amount_xof, operations.line_refundable(item)),
            mode=mode,
            reason=f"Rupture : {case.quantity} × {item.product_name}",
            proof=proof,
            by=by,
            key=key or f"rupture-{case.pk}-{timezone.now():%Y%m%d%H%M%S%f}",
            order_item=item,
        )
    except PaymentError as exc:
        raise ClaimError(str(exc)) from exc
    case.operation = op
    case.save(update_fields=["operation"])
    return op


# --- Clôture automatique (RG-CMD-05) ------------------------------------------------------------


def complete_delivered_orders(now=None) -> int:
    """« Livrée » depuis plus du délai de réclamation, sans réclamation en cours : « Terminée »."""
    limit = (now or timezone.now()) - timedelta(days=claim_days())
    count = 0
    candidates = (
        Order.objects.filter(status=OS.DELIVERED)
        .annotate(handed=Max("status_logs__created_at", filter=Q(status_logs__to_status=OS.DELIVERED)))
        .filter(handed__lt=limit)
        .exclude(items__claims__status__in=C.OPEN_STATUSES)
        .values_list("pk", flat=True)
        .distinct()
    )
    for pk in candidates:
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=pk)
            if (
                order.status != OS.DELIVERED
                or Claim.objects.filter(order_item__order=order, status__in=C.OPEN_STATUSES).exists()
            ):
                continue
            orders.change_status(
                order, OS.COMPLETED, note=f"Sans réclamation {claim_days()} jours après la remise"
            )
            count += 1
    return count


# --- Avis --------------------------------------------------------------------------------------


def reviewable(item: OrderItem) -> bool:
    """Un article se note une fois remis au client (au moins une pièce), une seule fois."""
    return livraisons.delivered(item) > 0 and not Review.objects.filter(order_item=item).exists()


@transaction.atomic
def leave_review(client, item: OrderItem, *, rating, comment="") -> Review:
    item = OrderItem.objects.select_for_update().select_related("order").get(pk=item.pk)
    if item.order.client_id != client.pk:
        raise ClaimError("Cette commande n’est pas la vôtre.")
    try:
        rating = int(rating)
    except (TypeError, ValueError):
        rating = 0
    if not 1 <= rating <= 5:
        raise ClaimError("Choisissez une note de 1 à 5.")
    if livraisons.delivered(item) <= 0:
        raise ClaimError("Vous pourrez noter cet article une fois reçu.")
    if Review.objects.filter(order_item=item).exists():
        raise ClaimError("Vous avez déjà donné votre avis sur cet article.")
    return Review.objects.create(
        order_item=item, client=client, rating=rating, comment=(comment or "").strip()[:1000]
    )
