"""Remboursements, avoirs et encaissements manuels.

- demander exige « payments.peut_rembourser » ; valider exige « payments.peut_valider_remboursement » ;
- toujours deux personnes (RG-ACC-04) : toute opération attend la validation d'une autre
  personne que la demandeuse, quel que soit son montant (lot 8, décision du 28/12/2026) ;
- plafond (RG-REM-01) : remboursements et avoirs ne dépassent jamais ce que la commande détient,
  ni, pour une ligne, ce qui a été payé pour elle ; vérifié sous verrou de la commande, à la
  demande et à l'exécution ;
- chaque demande porte une clé : renvoyée deux fois, elle ne crée qu'une opération.
"""

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.commandes import factures
from apps.commandes import services as orders
from apps.commandes.models import Order
from apps.journal import services as journal

from . import services
from .models import ManualOperation, Payment
from .services import EXPECTED_STATUS, PAID_STATUS, PaymentError

PERMISSION = "payments.peut_rembourser"
VALIDATION = "payments.peut_valider_remboursement"
OP = ManualOperation
K = Payment.Kind
L = services.L
PS = Payment.Status


def _allowed(user):
    if user is None or not user.is_active or not user.has_perm(PERMISSION):
        raise PaymentError("Vous n’avez pas le droit de demander un remboursement ou un encaissement.")


def _can_validate(user):
    if user is None or not user.is_active or not user.has_perm(VALIDATION):
        raise PaymentError("Vous n’avez pas le droit de valider un remboursement ou un encaissement.")


def line_paid(item) -> int:
    """Ce que le client a payé pour une ligne : prix unitaire figé × quantité."""
    return item.unit_price_xof * item.quantity


def line_refundable(item) -> int:
    """RG-REM-01 par ligne : payé moins ce qui est déjà rendu ou demandé (avoir compris)."""
    used = sum(
        item.refunds.filter(
            kind=OP.Kind.REFUND, status__in=(OP.Status.REQUESTED, OP.Status.DONE)
        ).values_list("amount_xof", flat=True)
    )
    return max(0, line_paid(item) - used)


def refundable(order: Order) -> int:
    """Ce qui peut encore être rendu : argent détenu moins les demandes en attente."""
    pending = sum(
        order.manual_operations.filter(kind=OP.Kind.REFUND, status=OP.Status.REQUESTED).values_list(
            "amount_xof", flat=True
        )
    )
    return max(0, services.held(order) - pending)


def _existing(key, order):
    op = ManualOperation.objects.filter(key=key).first()
    if op is not None and op.order_id != order.pk:
        raise PaymentError("Clé de demande déjà utilisée pour une autre commande.")
    return op


def _clean_key(key):
    key = (key or "").strip()
    if not key or len(key) > 64:
        raise PaymentError("Demande invalide : rechargez le formulaire.")
    return key


def request_refund(
    order, *, amount, mode, reason, by, key, proof="", order_item=None, request=None
) -> ManualOperation:
    """Demande un remboursement (ou un avoir) partiel ou total ; une autre personne le valide."""
    _allowed(by)
    key = _clean_key(key)
    reason, proof = (reason or "").strip(), (proof or "").strip()
    if not reason:
        raise PaymentError("Indiquez le motif du remboursement.")
    if mode not in OP.Mode.values:
        raise PaymentError("Mode de remboursement inconnu.")
    if mode == OP.Mode.MOBILE_MONEY and not proof:
        raise PaymentError("Indiquez la référence du remboursement Mobile Money (preuve).")
    if not isinstance(amount, int) or amount <= 0:
        raise PaymentError("Le montant doit être un nombre entier positif.")
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if op := _existing(key, order):
            return op
        if amount > refundable(order):
            raise PaymentError(f"Montant supérieur à ce qui reste remboursable ({refundable(order)} FCFA).")
        if order_item is not None:
            if order_item.order_id != order.pk:
                raise PaymentError("Cette ligne n’appartient pas à la commande.")
            if amount > line_refundable(order_item):
                raise PaymentError(
                    f"Montant supérieur à ce qui reste remboursable pour « {order_item.product_name} » "
                    f"({line_refundable(order_item)} FCFA payés et non encore rendus)."
                )
        op = _create(
            order,
            kind=OP.Kind.REFUND,
            mode=mode,
            amount=amount,
            reason=reason,
            proof=proof,
            by=by,
            key=key,
            order_item=order_item,
        )
        journal.record(
            journal.Action.REFUND,
            actor=by,
            obj=order,
            changes={"montant": amount, "mode": mode, "preuve": proof[:100], "operation": op.pk},
            note=f"Demande de remboursement : {reason}",
            request=request,
        )
    return op


def request_cash(order, *, amount, reason, proof, by, key, request=None) -> ManualOperation:
    """Encaissement en espèces ou par un autre moyen : preuve obligatoire, validé
    par une seconde personne si la double validation est active. Il règle le paiement
    attendu de la commande."""
    _allowed(by)
    key = _clean_key(key)
    reason, proof = (reason or "").strip(), (proof or "").strip()
    if not proof:
        raise PaymentError("Indiquez la preuve de l’encaissement (reçu, référence).")
    if not reason:
        raise PaymentError("Indiquez le motif de l’encaissement manuel.")
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order.pk)
        if op := _existing(key, order):
            return op
        step = _step_due(order, amount)
        op = _create(
            order, kind=OP.Kind.CASH, step=step, amount=amount, reason=reason, proof=proof, by=by, key=key
        )
        journal.record(
            journal.Action.PAYMENT,
            actor=by,
            obj=order,
            changes={"montant": amount, "etape": step, "preuve": proof[:100], "operation": op.pk},
            note=f"Demande d’encaissement manuel : {reason}",
            request=request,
        )
    return op


def _step_due(order, amount):
    step = next((kind for kind, status in EXPECTED_STATUS.items() if status == order.status), None)
    if step is None:
        raise PaymentError("Aucun paiement n’est attendu pour cette commande.")
    due = services.due_amount(order, step)
    if amount != due:
        raise PaymentError(f"L’encaissement manuel doit couvrir tout le reste à payer ({due} FCFA).")
    if order.payments.filter(kind=step, status__in=Payment.ACTIVE).exists():
        raise PaymentError("Un paiement Mobile Money est en cours pour cette étape.")
    if order.manual_operations.filter(kind=OP.Kind.CASH, status=OP.Status.REQUESTED).exists():
        raise PaymentError("Un encaissement manuel attend déjà sa validation.")
    return step


def _create(order, *, by, key, **fields):
    amount = fields.pop("amount")
    try:
        with transaction.atomic():
            return ManualOperation.objects.create(
                order=order, requested_by=by, key=key, amount_xof=amount, **fields
            )
    except IntegrityError:  # même clé envoyée en parallèle
        return ManualOperation.objects.get(key=key)


def approve(op, *, by, request=None) -> ManualOperation:
    _can_validate(by)
    with transaction.atomic():
        op = ManualOperation.objects.select_for_update().get(pk=op.pk)
        if op.status != OP.Status.REQUESTED:
            raise PaymentError("Cette opération a déjà été traitée.")
        if op.requested_by_id == by.pk:
            raise PaymentError("La validation doit être faite par une autre personne que la demandeuse.")
        _execute(op, decided_by=by, request=request)
    return op


def reject(op, *, by, reason="", request=None) -> ManualOperation:
    _can_validate(by)
    reason = (reason or "").strip()
    if not reason:
        raise PaymentError("Indiquez pourquoi la demande est rejetée.")
    with transaction.atomic():
        op = ManualOperation.objects.select_for_update().get(pk=op.pk)
        if op.status != OP.Status.REQUESTED:
            raise PaymentError("Cette opération a déjà été traitée.")
        if op.requested_by_id == by.pk:
            raise PaymentError("Une autre personne que la demandeuse doit traiter cette demande.")
        op.status, op.decided_by, op.decided_at = OP.Status.REJECTED, by, timezone.now()
        op.save(update_fields=["status", "decided_by", "decided_at"])
        # Rupture ou réclamation liée : de nouveau à traiter, avec une autre demande.
        op.stockouts.update(operation=None)
        op.claims.update(operation=None)
        journal.record(
            journal.Action.REFUND,
            actor=by,
            obj=op.order,
            note=f"Opération {op.pk} rejetée : {reason}"[:255],
            request=request,
        )
    return op


def _close_refund(order, *, by, executing):
    """Commande « En remboursement » : « Remboursée » quand plus rien n'est détenu ni en attente
    (l'opération en cours d'exécution n'est pas encore marquée faite)."""
    pending = (
        order.manual_operations.filter(kind=OP.Kind.REFUND, status=OP.Status.REQUESTED)
        .exclude(pk=executing.pk)
        .exists()
    )
    if order.status == Order.Status.REFUNDING and services.held(order) <= 0 and not pending:
        orders.change_status(order, Order.Status.REFUNDED, by=by, note="Remboursement terminé")


def _execute(op, *, decided_by, request=None):
    order = Order.objects.select_for_update().get(pk=op.order_id)
    if op.kind == OP.Kind.REFUND:
        if op.amount_xof > services.held(order):  # plafond revérifié sous verrou
            raise PaymentError(
                f"Montant supérieur à ce que la commande détient ({services.held(order)} FCFA)."
            )
        op.payment = services.give_back(
            order, op.amount_xof, mode=op.mode, reason=op.reason, proof=op.proof, by=op.requested_by
        )
        factures.issue_credit_note(order, amount=op.amount_xof, mode=op.mode, reason=op.reason)
        _close_refund(order, by=decided_by or op.requested_by, executing=op)
        # Le dossier lié (rupture ou réclamation) est réglé avec l'opération.
        now = timezone.now()
        op.stockouts.update(status="resolved", resolved_at=now)
        op.claims.update(status="resolved", resolved_at=now)
        if order.status != Order.Status.REFUNDED:  # sinon « Commande remboursée » part déjà
            from apps.notifications import services as notifications

            how = "en avoir pour une prochaine commande" if op.mode == OP.Mode.CREDIT else "par Mobile Money"
            notifications.order_inbox(
                order,
                "Remboursement effectué",
                f"Commande {order.number} : {op.amount_xof} FCFA vous ont été rendus {how}. "
                "La facture d'avoir est dans votre espace.",
            )
    else:
        if (
            order.status != EXPECTED_STATUS.get(op.step)
            or services.due_amount(order, op.step) != op.amount_xof
        ):
            raise PaymentError("La commande a changé depuis la demande : refaites-la.")
        op.payment = Payment.objects.create(
            order=order,
            kind=op.step,
            amount_xof=op.amount_xof,
            confirmed_amount_xof=op.amount_xof,
            provider="manual",
            provider_reference=op.proof[:100],
            status=PS.SUCCEEDED,
            paid_at=timezone.now(),
            created_by=op.requested_by,
        )
        services._write(
            order, L.CASH, op.amount_xof, step=op.step, payment=op.payment, note=op.proof, by=decided_by
        )
        orders.change_status(
            order, PAID_STATUS[op.step], by=decided_by, note=f"Encaissement manuel : {op.proof}"[:255]
        )
    op.status, op.decided_by, op.decided_at = OP.Status.DONE, decided_by, timezone.now()
    op.save(update_fields=["status", "decided_by", "decided_at", "payment"])
    journal.record(
        journal.Action.REFUND if op.kind == OP.Kind.REFUND else journal.Action.PAYMENT,
        actor=decided_by or op.requested_by,
        obj=order,
        changes={"montant": op.amount_xof, "operation": op.pk},
        note=f"{op.get_kind_display()} exécuté"
        + (" (validé par une seconde personne)" if decided_by else ""),
        request=request,
    )
