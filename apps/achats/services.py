"""Missions d'achat : seule porte d'entrée pour proposer, envoyer, exécuter et clore un achat.

RG-CMD-02 aucune mission pour une ligne non payée ; RG-CMD-03 missions proposées, regroupées par
fournisseur et par variante, puis ajustées et envoyées par l'entreprise ; RG-CMD-06 chaque
changement d'état passe par _set_status (date, utilisateur, commentaire) ; RG-MIS-01 aucune
donnée client ; RG-MIS-02 prix réel au-delà de la tolérance → accord de l'entreprise ;
RG-MIS-03 preuve d'achat obligatoire ; RG-MIS-04 achat partiel → dossier de rupture.

Les affectations (quantités) se modifient sous verrou des lignes de commande
(select_for_update) : la quantité affectée ne dépasse jamais la quantité commandée.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import PurePath

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext, ngettext

from apps.backoffice.models import PricingSettings
from apps.catalogue.templatetags.store import yuan
from apps.commandes import services as orders
from apps.commandes.models import Order, OrderItem, OrderStatusLog
from apps.comptes.langue import speaking_to
from apps.journal import services as journal
from apps.journal.models import AuditLog
from apps.notifications import services as notifications

from .models import MissionAllocation, MissionEvent, MissionLine, PurchaseMission, PurchaseProof, StockoutCase

S = PurchaseMission.Status
OS = Order.Status
PR = MissionLine.PriceReview

TRANSITIONS = {
    S.DRAFT: {S.SENT, S.CANCELLED},
    S.SENT: {S.ACCEPTED, S.REFUSED, S.CANCELLED},
    S.ACCEPTED: {S.PURCHASED, S.CANCELLED},
    S.PURCHASED: {S.PREPARING, S.HANDED_OVER},
    S.PREPARING: {S.HANDED_OVER},
    S.HANDED_OVER: {S.CLOSED},
    S.CLOSED: set(),
    S.REFUSED: set(),
    S.CANCELLED: set(),
}
INACTIVE = (S.REFUSED, S.CANCELLED)
# Achat fait : la ligne de commande est couverte (achetée ou en rupture).
BOUGHT = (S.PURCHASED, S.PREPARING, S.HANDED_OVER, S.CLOSED)
# Commandes payées, seules à pouvoir entrer dans une mission (RG-CMD-02).
PAID_ORDER_STATUSES = (OS.PAID, OS.PROCESSING)
PRICE_NOTE = "Prix réel annoncé"
DEFAULT_TOLERANCE = Decimal("0.03")
MAX_PROOF_BYTES = {PurchaseProof.Kind.VIDEO: 50 * 1024 * 1024}
MAX_PROOF_BYTES_DEFAULT = 10 * 1024 * 1024


class MissionError(Exception):
    pass


def _url(name, *args):
    return settings.SITE_URL.rstrip("/") + reverse(name, args=args)


def tolerance() -> Decimal:
    """RG-MIS-02 : écart toléré sur le prix d'achat réel (3 % par défaut, paramètre)."""
    current = PricingSettings.current()
    return current.mission_price_tolerance if current else DEFAULT_TOLERANCE


def _set_status(mission, to_status, by, note=""):
    """Seul point où le statut d'une mission change (RG-CMD-06). À appeler sous verrou."""
    if to_status not in TRANSITIONS[S(mission.status)]:
        raise MissionError(
            gettext("Passage impossible de « %(from)s » à « %(to)s ».")
            % {"from": mission.get_status_display(), "to": S(to_status).label}
        )
    before = mission.status
    mission.status = to_status
    mission.save()
    MissionEvent.objects.create(
        mission=mission, from_status=before, to_status=to_status, by=by, note=note[:255]
    )
    journal.record(
        journal.Action.MISSION, actor=by, obj=mission, changes={"status": [before, to_status]}, note=note
    )
    return mission


def _lock(mission) -> PurchaseMission:
    return PurchaseMission.objects.select_for_update().get(pk=mission.pk)


def _own(mission, supplier):
    if mission.supplier_id != supplier.pk:
        raise MissionError(gettext("Cette mission n'est pas la vôtre."))


# --- Quantités à acheter -----------------------------------------------------------------


def allocated(order_item) -> int:
    """Quantité déjà confiée à une mission active."""
    return (
        MissionAllocation.objects.filter(order_item=order_item)
        .exclude(mission_line__mission__status__in=INACTIVE)
        .aggregate(total=Sum("quantity"))["total"]
        or 0
    )


def items_to_buy(batch=None):
    """Lignes de commandes payées pas encore entièrement confiées à une mission (RG-CMD-02)."""
    items = (
        OrderItem.objects.filter(order__status__in=PAID_ORDER_STATUSES)
        .select_related("order", "product__supplier", "variant")
        .order_by("order__created_at", "pk")
    )
    if batch is not None:
        items = items.filter(order__batch=batch)
    return [item for item in items if item.quantity > allocated(item)]


def _reference_price(product, variant):
    if variant is not None and variant.price_cny is not None:
        return variant.price_cny
    return product.price_cny


@transaction.atomic
def propose_missions(by, batch=None):
    """RG-CMD-03 : une mission par fournisseur, une ligne par variante, en brouillon.

    Cinq commandes du même produit donnent une seule ligne, avec cinq affectations.
    Renvoie (missions créées, lignes sans fournisseur actif laissées de côté).
    """
    ids = [item.pk for item in items_to_buy(batch)]
    items = list(
        OrderItem.objects.select_for_update(of=("self",))
        .filter(pk__in=ids)
        .select_related("order", "product__supplier", "variant")
        .order_by("order__created_at", "pk")
    )
    groups = defaultdict(lambda: defaultdict(list))
    skipped = []
    for item in items:
        if item.order.status not in PAID_ORDER_STATUSES:
            continue
        remaining = item.quantity - allocated(item)
        supplier = item.product.supplier
        if remaining <= 0:
            continue
        if supplier is None or not supplier.is_active:
            skipped.append(item)
            continue
        groups[supplier][(item.product, item.variant)].append((item, remaining))
    missions = []
    for supplier, lines in groups.items():
        mission = PurchaseMission.objects.create(supplier=supplier, batch=batch, created_by=by)
        MissionEvent.objects.create(
            mission=mission, to_status=S.DRAFT, by=by, note="Proposée par la plateforme"
        )
        for (product, variant), parts in lines.items():
            line = MissionLine.objects.create(
                mission=mission,
                product=product,
                variant=variant,
                product_label=product.name_original or product.name,
                variant_label=(variant.label_original or variant.label) if variant else "",
                quantity=sum(quantity for _, quantity in parts),
                reference_price_cny=_reference_price(product, variant),
            )
            MissionAllocation.objects.bulk_create(
                MissionAllocation(mission_line=line, order_item=item, quantity=quantity)
                for item, quantity in parts
            )
        journal.record(journal.Action.MISSION, actor=by, obj=mission, changes={"status": ["", S.DRAFT]})
        missions.append(mission)
    return missions, skipped


# --- Brouillon : ajustements de l'entreprise ------------------------------------------------


def _draft(mission):
    mission = _lock(mission)
    if mission.status != S.DRAFT:
        raise MissionError("Seule une mission en brouillon se modifie.")
    return mission


@transaction.atomic
def update_draft(mission, by, *, instructions, deadline):
    mission = _draft(mission)
    mission.instructions, mission.deadline = instructions.strip(), deadline
    mission.save(update_fields=["instructions", "deadline", "updated_at"])
    return mission


@transaction.atomic
def update_line(line, by, *, quantity, reference_price_cny):
    _draft(line.mission)
    line = MissionLine.objects.select_for_update().get(pk=line.pk)
    needed = line.allocations.aggregate(total=Sum("quantity"))["total"] or 0
    if quantity < needed:
        raise MissionError(f"Au moins {needed} pièces : c'est ce que les clients ont payé.")
    if reference_price_cny is None or reference_price_cny <= 0:
        raise MissionError("Indiquez un prix de référence positif.")
    line.quantity, line.reference_price_cny = quantity, reference_price_cny
    line.save(update_fields=["quantity", "reference_price_cny"])
    return line


@transaction.atomic
def remove_line(line, by):
    """Retire une ligne du brouillon : ses quantités reviennent dans « à acheter »."""
    mission = _draft(line.mission)
    line.delete()
    journal.record(
        journal.Action.MISSION, actor=by, obj=mission, note=f"Ligne retirée : {line.product_label}"
    )


# --- Cycle de la mission ---------------------------------------------------------------------


def _orders_of(mission):
    """Commandes servies par la mission ; sans DISTINCT, pour pouvoir être verrouillées."""
    ids = MissionAllocation.objects.filter(mission_line__mission=mission).values("order_item__order_id")
    return Order.objects.filter(pk__in=ids).order_by("pk")


@transaction.atomic
def send_mission(mission, by):
    mission = _draft(mission)
    lines = list(mission.lines.all())
    if not lines:
        raise MissionError("La mission est vide : ajoutez une ligne ou annulez-la.")
    if mission.deadline is None or mission.deadline < timezone.localdate():
        raise MissionError("Indiquez une date limite d'achat, aujourd'hui ou plus tard.")
    unpaid = _orders_of(mission).exclude(status__in=PAID_ORDER_STATUSES)
    if unpaid.exists():  # RG-CMD-02 : vérifié de nouveau à l'envoi
        raise MissionError(
            f"Commande {unpaid.first().number} plus payée : retirez la ligne concernée ou annulez la mission."
        )
    mission.sent_at = timezone.now()
    _set_status(mission, S.SENT, by)
    supplier = mission.supplier
    with speaking_to(supplier):  # en anglais pour le fournisseur (§ 10)
        values = {
            "name": supplier.get_short_name(),
            "number": mission.number,
            "site": settings.SITE_NAME,
            "deadline": date_format(mission.deadline, gettext("d/m/Y")),
            "url": _url("supplier:mission", mission.pk),
        }
        values["articles"] = ngettext("%(n)s article", "%(n)s articles", len(lines)) % {"n": len(lines)}
        notifications.email_user(
            supplier.email,
            gettext("Nouvelle mission d'achat %(number)s – %(site)s") % values,
            gettext(
                "Bonjour %(name)s,\n\nUne mission d'achat vous attend : %(articles)s, "
                "à acheter avant le %(deadline)s.\n\n%(url)s\n\n%(site)s"
            )
            % values,
            user=supplier,
        )
    return mission


@transaction.atomic
def accept_mission(mission, supplier):
    mission = _lock(mission)
    _own(mission, supplier)
    _set_status(mission, S.ACCEPTED, supplier)
    for order in _orders_of(mission).select_for_update().filter(status=OS.PAID):
        orders.change_status(order, OS.PROCESSING, note=f"Mission {mission.number} acceptée")
    return mission


@transaction.atomic
def refuse_mission(mission, supplier, reason):
    mission = _lock(mission)
    _own(mission, supplier)
    if not reason.strip():
        raise MissionError(
            gettext("Indiquez pourquoi vous refusez : l'entreprise en a besoin pour réorganiser l'achat.")
        )
    mission.reason = reason.strip()[:255]
    _set_status(mission, S.REFUSED, supplier, mission.reason)
    notifications.email_team(
        f"Mission {mission.number} refusée – {settings.SITE_NAME}",
        f"{supplier.get_short_name()} refuse la mission {mission.number} : {mission.reason}\n"
        f"Les quantités reviennent dans « à acheter ».\n{_url('company:mission', mission.pk)}",
        permission="purchase_missions.change_purchasemission",
    )
    return mission


@transaction.atomic
def cancel_mission(mission, by, reason):
    mission = _lock(mission)
    if not reason.strip():
        raise MissionError("Indiquez le motif de l'annulation.")
    was_accepted = mission.status == S.ACCEPTED
    mission.reason = reason.strip()[:255]
    _set_status(mission, S.CANCELLED, by, mission.reason)
    if was_accepted:
        # Les commandes qui n'ont plus d'autre mission en cours redeviennent « Payée ».
        for order in _orders_of(mission).select_for_update().filter(status=OS.PROCESSING):
            other = MissionAllocation.objects.filter(
                order_item__order=order, mission_line__mission__status__in=(S.ACCEPTED, *BOUGHT)
            ).exclude(mission_line__mission=mission)
            if not other.exists():
                orders.change_status(order, OS.PAID, by=by, note=f"Mission {mission.number} annulée")
    if mission.sent_at:
        with speaking_to(mission.supplier):  # en anglais pour le fournisseur (§ 10)
            values = {
                "number": mission.number,
                "site": settings.SITE_NAME,
                "reason": mission.reason,
                "url": _url("supplier:mission", mission.pk),
            }
            notifications.email_user(
                mission.supplier.email,
                gettext("Mission %(number)s annulée – %(site)s") % values,
                gettext(
                    "La mission %(number)s est annulée : %(reason)s. N'achetez pas ces articles.\n\n%(url)s"
                )
                % values,
                user=mission.supplier,
            )
    return mission


@transaction.atomic
def mark_preparing(mission, supplier):
    mission = _lock(mission)
    _own(mission, supplier)
    return _set_status(mission, S.PREPARING, supplier)


@transaction.atomic
def hand_over(mission, supplier, note=""):
    mission = _lock(mission)
    _own(mission, supplier)
    return _set_status(mission, S.HANDED_OVER, supplier, note)


@transaction.atomic
def close_mission(mission, by):
    """L'entreprise clôt la mission une fois les colis reçus du fournisseur."""
    mission = _lock(mission)
    return _set_status(mission, S.CLOSED, by)


# --- Prix réel (RG-MIS-02) ----------------------------------------------------------------


def _over_tolerance(line, price) -> bool:
    return price > line.reference_price_cny * (1 + tolerance())


@transaction.atomic
def report_price(line, supplier, real_price_cny, note=""):
    """Le fournisseur annonce le prix réel. Au-delà de la tolérance, il attend l'accord."""
    mission = _lock(line.mission)
    _own(mission, supplier)
    if mission.status != S.ACCEPTED:
        raise MissionError(gettext("Le prix réel s'annonce sur une mission acceptée, avant l'achat."))
    if real_price_cny is None or real_price_cny <= 0:
        raise MissionError(gettext("Indiquez le prix réel, en CNY."))
    line = MissionLine.objects.select_for_update().get(pk=line.pk)
    line.real_price_cny, line.price_note = real_price_cny, note.strip()[:255]
    line.price_review = PR.PENDING if _over_tolerance(line, real_price_cny) else PR.NONE
    line.save(update_fields=["real_price_cny", "price_note", "price_review"])
    journal.record(
        journal.Action.MISSION,
        actor=supplier,
        obj=mission,
        note=f"{PRICE_NOTE} « {_line_label(line)} » : {yuan(real_price_cny)}"[:255],
    )
    if line.price_review == PR.PENDING:
        notifications.email_team(
            f"Prix d'achat à valider – mission {mission.number} – {settings.SITE_NAME}",
            f"« {line.product_label} » : {real_price_cny} CNY annoncés pour {line.reference_price_cny} CNY "
            f"de référence (tolérance {tolerance() * 100:.0f} %). Le fournisseur attend votre accord.\n"
            f"{_url('company:mission', mission.pk)}",
            permission="purchase_missions.peut_valider_prix",
        )
    return line


@transaction.atomic
def review_price(line, by, *, approve: bool, note=""):
    """L'entreprise accepte ou refuse un prix réel au-delà de la tolérance."""
    _lock(line.mission)
    line = MissionLine.objects.select_for_update().get(pk=line.pk)
    if line.price_review != PR.PENDING:
        raise MissionError("Aucun prix en attente de décision sur cette ligne.")
    if not approve and not note.strip():
        raise MissionError("Indiquez le motif du refus : le fournisseur le lira.")
    line.price_review = PR.APPROVED if approve else PR.REFUSED
    if note.strip():
        line.price_note = note.strip()[:255]
    line.save(update_fields=["price_review", "price_note"])
    journal.record(
        journal.Action.MISSION,
        actor=by,
        obj=line.mission,
        changes={
            "prix_reel": [str(line.reference_price_cny), str(line.real_price_cny)],
            "decision": line.price_review,
        },
        note=note,
    )
    return line


# --- Preuves et confirmation de l'achat (RG-MIS-03, RG-MIS-04) ------------------------------


def add_proof(mission, supplier, kind, upload):
    mission = PurchaseMission.objects.get(pk=mission.pk)
    _own(mission, supplier)
    if mission.status not in (S.ACCEPTED, S.PURCHASED):
        raise MissionError(gettext("Les preuves s'ajoutent pendant l'achat."))
    if kind not in PurchaseProof.Kind.values:
        raise MissionError(gettext("Type de preuve inconnu."))
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if extension not in PurchaseProof.EXTENSIONS[kind]:
        allowed = ", ".join(PurchaseProof.EXTENSIONS[kind])
        raise MissionError(
            gettext("Format refusé pour « %(kind)s » : %(formats)s.")
            % {"kind": PurchaseProof.Kind(kind).label, "formats": allowed}
        )
    limit = MAX_PROOF_BYTES.get(kind, MAX_PROOF_BYTES_DEFAULT)
    if upload.size > limit:
        raise MissionError(
            gettext("Fichier trop lourd : %(mb)s Mo au plus.") % {"mb": limit // (1024 * 1024)}
        )
    return PurchaseProof.objects.create(mission=mission, kind=kind, file=upload, uploaded_by=supplier)


def _paid_at(order):
    log = OrderStatusLog.objects.filter(order=order, to_status=OS.PAID).order_by("created_at").first()
    return log.created_at if log else order.created_at


def _open_stockouts(line) -> list[StockoutCase]:
    """La part non achetée est retirée d'abord aux commandes payées les dernières."""
    missing = line.quantity - line.quantity_purchased
    allocations = list(line.allocations.select_related("order_item__order"))
    spare = line.quantity - sum(a.quantity for a in allocations)  # quantité achetée en plus du besoin
    missing = max(0, missing - spare)
    cases = []
    for allocation in sorted(allocations, key=lambda a: _paid_at(a.order_item.order), reverse=True):
        if missing <= 0:
            break
        take = min(missing, allocation.quantity)
        cases.append(
            StockoutCase.objects.create(order_item=allocation.order_item, mission_line=line, quantity=take)
        )
        missing -= take
    return cases


def _covered(order) -> bool:
    """Toutes les pièces de la commande sont confiées à des missions dont l'achat est fait."""
    for item in order.items.all():
        bought = (
            MissionAllocation.objects.filter(
                order_item=item, mission_line__mission__status__in=BOUGHT
            ).aggregate(total=Sum("quantity"))["total"]
            or 0
        )
        if bought < item.quantity:
            return False
    return True


def _refresh_order(order, mission):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status != OS.PROCESSING or not _covered(order):
        return
    # Achat fait en partie : la commande reste « En traitement » ; la suite passe par les colis.
    missing = sum(case.quantity for case in StockoutCase.objects.filter(order_item__order=order))
    if missing >= sum(item.quantity for item in order.items.all()):
        orders.change_status(order, OS.UNAVAILABLE, note=f"Mission {mission.number} : aucun article acheté")


def _tell_client_about_stockouts(cases):
    by_order = defaultdict(list)
    for case in cases:
        by_order[case.order_item.order].append(case)
    for order, order_cases in by_order.items():
        detail = "\n".join(f"- {c.quantity} × {c.order_item.product_name}" for c in order_cases)
        notifications.email_user(
            order.client.email,
            f"Commande {order.number} : article(s) manquant(s) – {settings.SITE_NAME}",
            f"Bonjour {order.client.get_short_name()},\n\n"
            f"Notre partenaire en Chine n'a pas pu acheter :\n{detail}\n\n"
            "Le reste de votre commande suit son cours. Nous vous contactons pour vous rembourser la part "
            "manquante ou la convertir en avoir, à votre choix.\n\n"
            f"{_url('orders:detail', order.number)}\n\n"
            f"{settings.SITE_NAME}",
            user=order.client,
        )


@transaction.atomic
def confirm_purchase(mission, supplier, quantities: dict):
    """Le fournisseur confirme ce qu'il a acheté, ligne par ligne, preuves à l'appui.

    `quantities` : {pk de ligne: quantité achetée}. Une ligne achetée en partie ouvre un dossier
    de rupture pour la part manquante (RG-MIS-04).
    """
    mission = _lock(mission)
    _own(mission, supplier)
    if mission.status != S.ACCEPTED:
        raise MissionError(gettext("L'achat se confirme sur une mission acceptée."))
    lines = list(mission.lines.select_for_update())
    bought_any = False
    for line in lines:
        quantity = quantities.get(line.pk)
        product = {"product": line.product_label, "max": line.quantity}
        if quantity is None or quantity < 0 or quantity > line.quantity:
            raise MissionError(gettext("« %(product)s » : quantité achetée entre 0 et %(max)s.") % product)
        if quantity == 0:
            continue
        bought_any = True
        if line.real_price_cny is None:
            raise MissionError(gettext("« %(product)s » : indiquez d'abord le prix réel.") % product)
        if line.price_review == PR.PENDING:
            raise MissionError(
                gettext("« %(product)s » : attendez l'accord de l'entreprise sur le prix.") % product
            )
        if line.price_review == PR.REFUSED:
            raise MissionError(
                gettext("« %(product)s » : prix refusé par l'entreprise, n'achetez pas.") % product
            )
        if _over_tolerance(line, line.real_price_cny) and line.price_review != PR.APPROVED:
            raise MissionError(
                gettext("« %(product)s » : prix au-delà de la tolérance, accord requis.") % product
            )
    if bought_any:
        kinds = set(mission.proofs.values_list("kind", flat=True))
        if PurchaseProof.Kind.INVOICE not in kinds or not kinds & {
            PurchaseProof.Kind.PHOTO,
            PurchaseProof.Kind.VIDEO,
        }:
            raise MissionError(
                gettext(
                    "Ajoutez la facture ou le reçu, et au moins une photo ou une vidéo des articles achetés."
                )
            )
    cases = []
    for line in lines:
        line.quantity_purchased = quantities[line.pk]
        line.save(update_fields=["quantity_purchased"])
        if line.missing:
            cases += _open_stockouts(line)
    mission.purchased_at = timezone.now()
    missing = sum(line.missing for line in lines)
    _set_status(mission, S.PURCHASED, supplier, f"{missing} pièce(s) manquante(s)" if missing else "")
    for order in _orders_of(mission):
        _refresh_order(order, mission)
    if cases:
        _tell_client_about_stockouts(cases)
        notifications.email_team(
            f"Rupture partielle – mission {mission.number} – {settings.SITE_NAME}",
            f"{len(cases)} dossier(s) de rupture ouverts.\n{_url('company:mission', mission.pk)}",
            permission="purchase_missions.view_stockoutcase",
        )
    return mission


# --- Lots de vente (RG-CMD-01) -----------------------------------------------------------


@transaction.atomic
def open_batch(name, closes_at, by):
    from apps.commandes.models import SalesBatch

    if SalesBatch.objects.select_for_update().filter(status=SalesBatch.Status.OPEN).exists():
        raise MissionError("Un lot est déjà ouvert : clôturez-le d'abord.")
    if closes_at <= timezone.now():
        raise MissionError("La date de clôture doit être dans le futur.")
    if not name.strip():
        raise MissionError("Donnez un nom au lot.")
    if SalesBatch.objects.filter(name=name.strip()).exists():
        raise MissionError("Ce nom de lot existe déjà.")
    return SalesBatch.objects.create(name=name.strip(), closes_at=closes_at, created_by=by)


@transaction.atomic
def close_batch(batch, by=None):
    from apps.commandes.models import SalesBatch

    batch = SalesBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.status != SalesBatch.Status.OPEN:
        raise MissionError("Ce lot est déjà clôturé.")
    batch.status, batch.closed_at = SalesBatch.Status.CLOSED, timezone.now()
    batch.save(update_fields=["status", "closed_at"])
    journal.record(journal.Action.MISSION, actor=by, obj=batch, note=f"Lot « {batch.name} » clôturé")
    notifications.email_team(
        f"Lot « {batch.name} » clôturé – {settings.SITE_NAME}",
        f"{batch.order_count} commande(s) reçue(s). Proposez les missions d'achat :\n"
        f"{_url('company:missions')}",
        permission="purchase_missions.add_purchasemission",
    )
    return batch


def close_due_batches(now=None) -> int:
    from apps.commandes.models import SalesBatch

    count = 0
    for batch in SalesBatch.objects.filter(
        status=SalesBatch.Status.OPEN, closes_at__lte=now or timezone.now()
    ):
        close_batch(batch)
        count += 1
    return count


def overdue_missions(today: date | None = None):
    """Missions envoyées ou acceptées dont la date limite est passée (tableau de bord)."""
    return PurchaseMission.objects.filter(
        status__in=[S.SENT, S.ACCEPTED], deadline__lt=today or timezone.localdate()
    )


# --- Lecture pour les écrans (refonte A) ----------------------------------------------------------

FRIEZE = (S.SENT, S.ACCEPTED, S.PURCHASED, S.PREPARING, S.HANDED_OVER)


def _line_label(line) -> str:
    return f"{line.product_label} – {line.variant_label}" if line.variant_label else line.product_label


def line_price_ok(line) -> bool:
    """Le prix permet l'achat : saisi, dans la tolérance ou accepté (mêmes règles que confirm_purchase)."""
    if line.real_price_cny is None or line.price_review in (PR.PENDING, PR.REFUSED):
        return False
    return not _over_tolerance(line, line.real_price_cny) or line.price_review == PR.APPROVED


def purchase_checklist(mission, lines=None) -> dict:
    """Ce qui manque encore pour confirmer l'achat de toutes les quantités (RG-MIS-02, RG-MIS-03).

    Lecture seule : `confirm_purchase` reste seul juge ; cette liste explique d'avance ses refus.
    """
    lines = list(mission.lines.all()) if lines is None else lines
    kinds = set(mission.proofs.values_list("kind", flat=True))
    has_invoice = PurchaseProof.Kind.INVOICE in kinds
    has_media = bool(kinds & {PurchaseProof.Kind.PHOTO, PurchaseProof.Kind.VIDEO})
    missing = []
    for line in lines:
        if line.real_price_cny is None:
            missing.append(gettext("le prix de « %(product)s »") % {"product": _line_label(line)})
        elif line.price_review == PR.PENDING:
            missing.append(
                gettext("l’accord de l’entreprise pour « %(product)s »") % {"product": _line_label(line)}
            )
        elif line.price_review == PR.REFUSED:
            missing.append(
                gettext("un nouveau prix pour « %(product)s » (prix refusé)") % {"product": _line_label(line)}
            )
    if not has_invoice:
        missing.append(gettext("la facture ou le reçu"))
    if not has_media:
        missing.append(gettext("une photo ou une vidéo des articles"))
    return {
        # Prix annoncés, accord en attente compris ; un prix refusé est à annoncer de nouveau.
        "prices_done": sum(
            1 for line in lines if line.real_price_cny is not None and line.price_review != PR.REFUSED
        ),
        "prices_total": len(lines),
        "proofs_done": int(has_invoice) + int(has_media),
        "proofs_total": 2,
        "has_invoice": has_invoice,
        "has_media": has_media,
        "missing": missing,
        "ready": bool(lines) and not missing,
    }


def named_proofs(mission) -> list[PurchaseProof]:
    """Preuves de la mission, avec le nom du fichier à afficher."""
    proofs = list(mission.proofs.select_related("uploaded_by"))
    for proof in proofs:
        proof.filename = PurePath(proof.file.name).name
    return proofs


def history(mission, proofs) -> list[dict]:
    """Historique de la mission, du plus récent au plus ancien : étapes, prix annoncés, preuves."""
    rows = [
        {"at": e.created_at, "by": e.by, "label": e.get_to_status_display(), "note": e.note}
        for e in mission.events.select_related("by")
    ]
    rows += [
        {"at": p.created_at, "by": p.uploaded_by, "label": f"Preuve ajoutée : {p.get_kind_display().lower()}"}
        for p in proofs
    ]
    prices = AuditLog.objects.filter(
        object_type=mission._meta.label, object_id=str(mission.pk), note__startswith=PRICE_NOTE
    )
    rows += [{"at": a.created_at, "by": a.actor, "label": a.note} for a in prices.select_related("actor")]
    return sorted(rows, key=lambda row: row["at"], reverse=True)


def frieze(mission) -> list[dict]:
    """Frise des étapes : date de passage tirée de l'historique, étape courante, à venir."""
    reached = {}
    for event in mission.events.all():
        reached.setdefault(event.to_status, event.created_at)
    current = mission.status
    steps = []
    for status in FRIEZE:
        steps.append(
            {
                "label": S(status).label,
                "at": reached.get(status),
                "done": status in reached,
                "current": status == current,
            }
        )
    return steps


def price_gap(line, rate=None) -> dict | None:
    """Écart d'un prix réel sur la référence : %, surcoût en yuans et, si un taux existe, en FCFA."""
    if line.real_price_cny is None:
        return None
    unit = line.real_price_cny - line.reference_price_cny
    extra_cny = unit * line.quantity
    extra_xof = None
    if rate is not None:
        extra_xof = int((extra_cny * rate.cny_to_xof).quantize(Decimal("1")))
    return {
        "pct": unit / line.reference_price_cny,
        "extra_cny": extra_cny,
        "extra_xof": extra_xof,
    }
