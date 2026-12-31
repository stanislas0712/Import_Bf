"""Colis, expéditions, douane et réception (cahier v2, § 6, RG-EXP-01 à 03).

Quantités, pour une ligne de commande :
- attendue : commandée, moins les pièces en rupture à l'achat (dossiers de rupture) ;
- reçue : affectée à la réception d'un colis ;
- réservée : prise par une livraison (voir livraisons.py).
La commande passe « En attente de livraison » quand toutes ses pièces attendues sont reçues
(RG-CMD-04). Tous les changements d'état passent par ces fonctions, dans une transaction.
"""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, ngettext

from apps.achats.models import MissionLine, PurchaseMission, StockoutCase
from apps.achats.services import _paid_at
from apps.commandes import services as orders
from apps.commandes.models import Order, OrderItem
from apps.journal import services as journal

from .models import (
    CustomsDeclaration,
    Parcel,
    ParcelItem,
    ParcelPhoto,
    ReceivedAllocation,
    Shipment,
    ShipmentEvent,
)

S = Shipment.Status
OS = Order.Status
MS = PurchaseMission.Status

TRANSITIONS = {
    S.BUILDING: {S.SHIPPED},
    S.SHIPPED: {S.IN_TRANSIT, S.ARRIVED},
    S.IN_TRANSIT: {S.ARRIVED},
    S.ARRIVED: {S.IN_CUSTOMS},
    S.IN_CUSTOMS: {S.CLEARED, S.BLOCKED},
    S.BLOCKED: {S.IN_CUSTOMS, S.CLEARED},
    # « Réceptionnée » : seulement par receive_shipment, qui compte chaque colis.
    S.CLEARED: set(),
    S.RECEIVED: set(),
}
# Missions dont les achats peuvent être mis en colis.
PACKABLE_MISSIONS = (MS.PURCHASED, MS.PREPARING, MS.HANDED_OVER)
PHOTO_MAX_BYTES = 10 * 1024 * 1024
DOCUMENT_EXTENSIONS = ("pdf", "jpg", "jpeg", "png", "webp")
PHOTO_EXTENSIONS = ("jpg", "jpeg", "png", "webp")


class ShipmentError(Exception):
    pass


def _total(queryset, field="quantity") -> int:
    return queryset.aggregate(total=Sum(field))["total"] or 0


# --- Quantités --------------------------------------------------------------------------------


def packed(line: MissionLine) -> int:
    return _total(ParcelItem.objects.filter(mission_line=line))


def packable(line: MissionLine) -> int:
    """Pièces achetées pas encore mises en colis (§ 9 : jamais plus que l'achat)."""
    return max(0, (line.quantity_purchased or 0) - packed(line))


def expected(item: OrderItem) -> int:
    missing = _total(StockoutCase.objects.filter(order_item=item))
    return max(0, item.quantity - missing)


def received(item: OrderItem) -> int:
    return _total(ReceivedAllocation.objects.filter(order_item=item))


def _check_file(upload, extensions, label):
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if extension not in extensions:
        raise ShipmentError(
            gettext("%(label)s : format refusé. Formats acceptés : %(formats)s.")
            % {"label": label, "formats": ", ".join(extensions)}
        )
    if upload.size > PHOTO_MAX_BYTES:
        raise ShipmentError(gettext("%(label)s : fichier trop lourd, 10 Mo au plus.") % {"label": label})


def _decimal(value) -> Decimal | None:
    try:
        number = Decimal(str(value).replace(",", ".").strip())
    except (InvalidOperation, AttributeError):
        return None
    return number if number.is_finite() else None


# --- Colis -----------------------------------------------------------------------------------


def lines_to_pack(supplier):
    """Lignes de mission du fournisseur avec des pièces achetées encore hors colis."""
    lines = MissionLine.objects.filter(
        mission__supplier=supplier, mission__status__in=PACKABLE_MISSIONS, quantity_purchased__gt=0
    ).select_related("mission")
    return [(line, packable(line)) for line in lines if packable(line) > 0]


@transaction.atomic
def create_parcel(by, *, supplier, quantities: dict, weight_kg, length_cm, width_cm, height_cm) -> Parcel:
    """Colis d'un fournisseur. `quantities` : {ligne de mission : quantité}."""
    weight = _decimal(weight_kg)
    if weight is None or weight <= 0:
        raise ShipmentError(gettext("Indiquez le poids du colis en kg, par exemple 12,5."))
    try:
        dims = [int(value) for value in (length_cm, width_cm, height_cm)]
    except (TypeError, ValueError):
        dims = []
    if len(dims) != 3 or min(dims) <= 0 or max(dims) > 1000:
        raise ShipmentError(gettext("Indiquez les trois dimensions du colis en centimètres."))
    wanted = {int(pk): int(qty) for pk, qty in quantities.items() if qty}
    if not wanted:
        raise ShipmentError(gettext("Le colis est vide : indiquez au moins une quantité."))
    lines = {
        line.pk: line
        for line in MissionLine.objects.select_for_update().filter(
            pk__in=wanted, mission__supplier=supplier, mission__status__in=PACKABLE_MISSIONS
        )
    }
    if set(lines) != set(wanted):
        raise ShipmentError(
            gettext("Un article ne peut pas être mis en colis : sa mission n'est pas achetée.")
        )
    for pk, quantity in wanted.items():
        free = packable(lines[pk])
        if quantity < 0 or quantity > free:
            raise ShipmentError(
                ngettext(
                    "« %(product)s » : %(n)s pièce achetée reste à mettre en colis.",
                    "« %(product)s » : %(n)s pièces achetées restent à mettre en colis.",
                    free,
                )
                % {"product": lines[pk].product_label, "n": free}
            )
    parcel = Parcel.objects.create(
        supplier=supplier,
        weight_kg=weight,
        length_cm=dims[0],
        width_cm=dims[1],
        height_cm=dims[2],
        created_by=by,
    )
    ParcelItem.objects.bulk_create(
        ParcelItem(parcel=parcel, mission_line=lines[pk], quantity=quantity)
        for pk, quantity in wanted.items()
    )
    journal.record(journal.Action.SHIPMENT, actor=by, obj=parcel, note=f"Colis créé ({weight} kg)")
    return parcel


def add_parcel_photo(parcel, by, upload) -> ParcelPhoto:
    if parcel.shipment_id and parcel.shipment.status != S.BUILDING:
        raise ShipmentError(gettext("Le colis est parti : ses photos ne changent plus."))
    _check_file(upload, PHOTO_EXTENSIONS, gettext_lazy("Photo"))
    return ParcelPhoto.objects.create(parcel=parcel, file=upload, uploaded_by=by)


@transaction.atomic
def delete_parcel(parcel, by):
    parcel = Parcel.objects.select_for_update().get(pk=parcel.pk)
    if parcel.shipment_id:
        raise ShipmentError(gettext("Retirez d'abord le colis de son expédition."))
    for photo in parcel.photos.all():
        photo.file.delete(save=False)
    journal.record(journal.Action.SHIPMENT, actor=by, obj=parcel, note="Colis supprimé avant expédition")
    parcel.delete()


# --- Expéditions -------------------------------------------------------------------------------


def _set_status(shipment, to_status, by, note=""):
    if to_status not in TRANSITIONS[S(shipment.status)]:
        raise ShipmentError(
            f"Passage impossible de « {shipment.get_status_display()} » à « {S(to_status).label} »."
        )
    from_status = shipment.status
    shipment.status = to_status
    shipment.save(update_fields=["status", "shipped_at", "received_at", "updated_at"])
    ShipmentEvent.objects.create(
        shipment=shipment, from_status=from_status, to_status=to_status, by=by, note=note
    )
    journal.record(
        journal.Action.SHIPMENT,
        actor=by,
        obj=shipment,
        changes={"status": [from_status, to_status]},
        note=note,
    )
    return shipment


def _lock(shipment) -> Shipment:
    return Shipment.objects.select_for_update().get(pk=shipment.pk)


@transaction.atomic
def create_shipment(by, *, mode, carrier="", tracking="") -> Shipment:
    shipment = Shipment.objects.create(
        mode=mode, carrier=carrier.strip(), tracking=tracking.strip(), created_by=by
    )
    ShipmentEvent.objects.create(shipment=shipment, to_status=S.BUILDING, by=by)
    journal.record(journal.Action.SHIPMENT, actor=by, obj=shipment, note="Expédition créée")
    return shipment


@transaction.atomic
def add_parcels(shipment, parcels, by):
    """RG-EXP-02 : des colis de plusieurs commandes et fournisseurs dans une expédition."""
    shipment = _lock(shipment)
    if shipment.status != S.BUILDING:
        raise ShipmentError("L'expédition est partie : on n'y ajoute plus de colis.")
    added = []
    for parcel in Parcel.objects.select_for_update().filter(pk__in=[p.pk for p in parcels]):
        if parcel.shipment_id:
            raise ShipmentError(f"Le colis {parcel.number} est déjà dans une expédition.")
        if not parcel.photos.exists():
            raise ShipmentError(f"Le colis {parcel.number} n'a pas de photo (RG-EXP-01) : ajoutez-en une.")
        parcel.shipment = shipment
        parcel.save(update_fields=["shipment"])
        added.append(parcel)
    return added


@transaction.atomic
def remove_parcel(shipment, parcel, by):
    shipment = _lock(shipment)
    if shipment.status != S.BUILDING or parcel.shipment_id != shipment.pk:
        raise ShipmentError("Seul un colis d'une expédition en constitution peut en être retiré.")
    Parcel.objects.filter(pk=parcel.pk).update(shipment=None)


@transaction.atomic
def advance(shipment, to_status, by, note="") -> Shipment:
    shipment = _lock(shipment)
    if to_status not in TRANSITIONS[S(shipment.status)]:
        raise ShipmentError(
            f"Passage impossible de « {shipment.get_status_display()} » à « {S(to_status).label} »."
        )
    if to_status == S.SHIPPED:
        if not shipment.parcels.exists():
            raise ShipmentError("L'expédition est vide : ajoutez au moins un colis.")
        shipment.shipped_at = timezone.now()
    if to_status == S.CLEARED and not hasattr(shipment, "customs"):
        raise ShipmentError("Enregistrez d'abord la déclaration en douane.")
    if to_status == S.BLOCKED and not note.strip():
        raise ShipmentError("Indiquez pourquoi l'expédition est bloquée en douane.")
    shipment = _set_status(shipment, to_status, by, note.strip()[:255])
    if to_status in SHIPMENT_INBOX:
        _tell_clients(shipment, *SHIPMENT_INBOX[to_status])
    return shipment


# Cahier v2, § 8 : « expédition » et « arrivée au Burkina » partent par e-mail et dans l'espace.
SHIPMENT_INBOX = {
    S.SHIPPED: ("Articles expédiés", "Une partie ou la totalité de la commande {number} a quitté la Chine."),
    S.ARRIVED: ("Arrivée au Burkina", "Les articles de la commande {number} sont arrivés au Burkina Faso."),
}


def _tell_clients(shipment, title, text):
    from apps.notifications import services as notifications

    concerned = (
        Order.objects.filter(
            items__allocations__mission_line__parcel_items__parcel__shipment=shipment,
        )
        .distinct()
        .select_related("client")
    )
    for order in concerned:
        notifications.order_inbox(order, title, text.format(number=order.number))


@transaction.atomic
def declare_customs(shipment, by, *, reference, duties_xof, document=None) -> CustomsDeclaration:
    shipment = _lock(shipment)
    if shipment.status not in (S.ARRIVED, S.IN_CUSTOMS, S.BLOCKED):
        raise ShipmentError("La déclaration se fait une fois l'expédition arrivée au Burkina.")
    if not str(reference or "").strip():
        raise ShipmentError("Indiquez la référence de la déclaration en douane.")
    try:
        duties = int(duties_xof)
    except (TypeError, ValueError):
        duties = -1
    if duties < 0:
        raise ShipmentError("Indiquez les droits payés en FCFA, sans décimales (0 si rien).")
    if document is not None:
        _check_file(document, DOCUMENT_EXTENSIONS, "Justificatif")
    declaration, _ = CustomsDeclaration.objects.update_or_create(
        shipment=shipment,
        defaults={"reference": str(reference).strip()[:80], "duties_xof": duties, "declared_by": by},
    )
    if document is not None:
        declaration.document = document
        declaration.save(update_fields=["document"])
    journal.record(
        journal.Action.SHIPMENT,
        actor=by,
        obj=shipment,
        note=f"Déclaration {declaration.reference} : {duties} FCFA",
    )
    return declaration


# --- Réception -----------------------------------------------------------------------------------


def _allocate(parcel_item) -> set:
    """Affecte les pièces d'un contenu de colis aux commandes, payées les premières d'abord."""
    allocations = sorted(
        parcel_item.mission_line.allocations.select_related("order_item__order"),
        key=lambda a: (_paid_at(a.order_item.order), a.order_item.pk),
    )
    left = parcel_item.quantity
    touched = set()
    for allocation in allocations:
        if left <= 0:
            break
        item = OrderItem.objects.select_for_update().get(pk=allocation.order_item_id)
        need = min(allocation.quantity, expected(item)) - received(item)
        take = min(left, need)
        if take > 0:
            ReceivedAllocation.objects.create(parcel_item=parcel_item, order_item=item, quantity=take)
            left -= take
            touched.add(item.order_id)
    return touched  # le reste éventuel est du stock en plus des commandes


def is_fully_received(order) -> bool:
    items = list(order.items.all())
    return any(expected(i) for i in items) and all(received(i) >= expected(i) for i in items)


def refresh_order(order, by=None, note=""):
    order = Order.objects.select_for_update().get(pk=order.pk)
    if order.status == OS.PROCESSING and is_fully_received(order):
        orders.change_status(order, OS.AWAITING_DELIVERY, by=by, note=note)
    return order


@transaction.atomic
def receive_shipment(shipment, by, *, received_parcels) -> dict:
    """RG-EXP-03 : chaque colis est compté, reçu ou manquant ; les reçus sont affectés."""
    shipment = _lock(shipment)
    if shipment.status != S.CLEARED:
        raise ShipmentError("La réception se fait une fois l'expédition dédouanée.")
    wanted = {int(pk) for pk in received_parcels}
    parcels = list(shipment.parcels.select_for_update())
    if not wanted <= {p.pk for p in parcels}:
        raise ShipmentError("Un colis coché n'appartient pas à cette expédition.")
    now = timezone.now()
    touched, missing = set(), []
    for parcel in parcels:
        if parcel.pk in wanted:
            parcel.status, parcel.received_at = Parcel.Status.RECEIVED, now
            for content in parcel.items.select_related("mission_line"):
                touched |= _allocate(content)
        else:
            parcel.status = Parcel.Status.MISSING
            missing.append(parcel.number)
        parcel.save(update_fields=["status", "received_at"])
    from_status = shipment.status
    shipment.received_at = now
    shipment.status = S.RECEIVED
    shipment.save(update_fields=["status", "received_at", "updated_at"])
    note = f"{len(wanted)} colis reçu(s)" + (f", manquant(s) : {', '.join(missing)}" if missing else "")
    ShipmentEvent.objects.create(
        shipment=shipment, from_status=from_status, to_status=S.RECEIVED, by=by, note=note
    )
    journal.record(
        journal.Action.SHIPMENT,
        actor=by,
        obj=shipment,
        changes={"status": [from_status, S.RECEIVED]},
        note=note,
    )
    ready = []
    for order in Order.objects.filter(pk__in=touched).order_by("pk"):
        order = refresh_order(order, by, f"Expédition {shipment.number} réceptionnée")
        if order.status == OS.AWAITING_DELIVERY:
            ready.append(order)
    return {"orders": sorted(touched), "ready": ready, "missing": missing}


def parcels_for_order(order):
    """Colis qui portent des articles de la commande (frise par colis côté client)."""
    lines = MissionLine.objects.filter(allocations__order_item__order=order).values("pk")
    return (
        Parcel.objects.filter(items__mission_line__in=lines)
        .select_related("shipment")
        .prefetch_related("items__mission_line")
        .distinct()
        .order_by("created_at")
    )


def client_parcels(order) -> list[dict]:
    """Colis vus par le client : numéro, étape et ses propres articles, rien des autres clients."""
    from apps.achats.models import MissionAllocation

    names = {}
    for allocation in MissionAllocation.objects.filter(order_item__order=order).select_related("order_item"):
        names.setdefault(allocation.mission_line_id, set()).add(allocation.order_item.product_name)
    rows = []
    for parcel in parcels_for_order(order):
        mine = set()
        for content in parcel.items.all():
            mine |= names.get(content.mission_line_id, set())
        rows.append({"parcel": parcel, "products": sorted(mine)})
    return rows


def order_progress(order) -> list[dict]:
    """Pour chaque ligne : attendue, reçue, livrée (écrans entreprise et client)."""
    from .livraisons import delivered, reserved

    rows = []
    for item in order.items.all():
        rows.append(
            {
                "item": item,
                "expected": expected(item),
                "received": received(item),
                "reserved": reserved(item),
                "delivered": delivered(item),
            }
        )
    return rows
