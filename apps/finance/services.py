"""Dépenses réelles, répartition et marges : seule porte d'entrée (cahier v2, § 5, lot 7).

- Une dépense appartient à un lot : une mission d'achat (marchandise, commission, transfert,
  transport en Chine ; RG-MIS-05) ou une expédition (fret, assurance, droits, transit).
- Elle se répartit sur les lignes de commande réellement servies par ce lot : quantités
  achetées pour une mission, quantités reçues pour une expédition. Clé au choix : poids réel,
  poids volumétrique, volume, valeur ou répartition manuelle.
- La somme répartie est égale à la dépense, au franc près (méthode du plus fort reste).
- Un lot clôturé (droit de validation) est figé : plus aucune dépense ajoutée, modifiée,
  répartie ou supprimée.
- Marge réelle = marge prévue − écart, l'écart étant (coût réel − coût prévu) sur les postes
  couverts par des dépenses. Les postes sans dépense gardent leur montant prévu.
"""

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.achats.models import MissionAllocation, PurchaseMission, StockoutCase
from apps.backoffice.models import FreightRate
from apps.expeditions.models import ReceivedAllocation, Shipment
from apps.journal import services as journal

from .models import MAX_PROOF_BYTES, Expense, ExpenseAllocation, LotClosure

K = Expense.Kind
KEY = Expense.Key
MISSION_KINDS = (K.GOODS, K.COMMISSION, K.TRANSFER, K.CHINA_TRANSPORT, K.OTHER)
SHIPMENT_KINDS = (K.FREIGHT, K.INSURANCE, K.DUTIES, K.TRANSIT, K.OTHER)
COST_POSTES = [k for k, _ in K.choices if k != K.OTHER]  # postes 1 à 8 du calcul de prix
BOUGHT = (
    PurchaseMission.Status.PURCHASED,
    PurchaseMission.Status.PREPARING,
    PurchaseMission.Status.HANDED_OVER,
    PurchaseMission.Status.CLOSED,
)
UNIT = Decimal("1")


class FinanceError(Exception):
    pass


def _lot_fields(lot) -> dict:
    if isinstance(lot, PurchaseMission):
        return {"mission": lot}
    if isinstance(lot, Shipment):
        return {"shipment": lot}
    raise FinanceError("Une dépense se rattache à une mission d'achat ou à une expédition.")


def kinds_for(lot):
    return MISSION_KINDS if isinstance(lot, PurchaseMission) else SHIPMENT_KINDS


def closure(lot):
    return LotClosure.objects.filter(**_lot_fields(lot)).first()


def _check_open(lot):
    if LotClosure.objects.filter(**_lot_fields(lot)).exists():
        raise FinanceError("Ce lot est clôturé : ses dépenses ne changent plus.")


def _lock_lot(lot):
    model = type(lot)
    return model.objects.select_for_update().get(pk=lot.pk)


# --- Lignes servies par un lot --------------------------------------------------------------------


def served_lines(lot) -> dict:
    """{ligne de commande : quantité servie par ce lot}.

    Mission : quantité affectée moins les ruptures, une fois l'achat confirmé.
    Expédition : quantité reçue à la réception (RG-EXP-03).
    """
    served = defaultdict(int)
    if isinstance(lot, PurchaseMission):
        if lot.status not in BOUGHT:
            return {}
        allocations = MissionAllocation.objects.filter(mission_line__mission=lot).select_related(
            "order_item__product", "order_item__variant"
        )
        missing = defaultdict(int)
        for case in StockoutCase.objects.filter(mission_line__mission=lot):
            missing[(case.mission_line_id, case.order_item_id)] += case.quantity
        for allocation in allocations:
            quantity = allocation.quantity - missing[(allocation.mission_line_id, allocation.order_item_id)]
            if quantity > 0:
                served[allocation.order_item] += quantity
    else:
        for received in ReceivedAllocation.objects.filter(parcel_item__parcel__shipment=lot).select_related(
            "order_item__product", "order_item__variant"
        ):
            served[received.order_item] += received.quantity
    return dict(served)


# --- Clés de répartition ------------------------------------------------------------------------


def _weight(item):
    if item.variant_id and item.variant.weight_kg:
        return item.variant.weight_kg
    return item.product.weight_kg


def _volume(item):
    p = item.product
    if not (p.length_cm and p.width_cm and p.height_cm):
        return None
    return p.length_cm * p.width_cm * p.height_cm


def _volumetric_divisor():
    rate = FreightRate.current(mode="air")
    if rate is None:
        raise FinanceError("Aucun tarif de fret aérien : son diviseur volumétrique est nécessaire.")
    return Decimal(rate.volumetric_divisor)


def basis(key, served: dict) -> dict:
    """Poids de chaque ligne pour une clé : mesure unitaire × quantité servie."""
    weights, missing = {}, []
    divisor = _volumetric_divisor() if key == KEY.VOLUMETRIC else None
    for item, quantity in served.items():
        if key == KEY.WEIGHT:
            unit = _weight(item)
        elif key in (KEY.VOLUME, KEY.VOLUMETRIC):
            unit = _volume(item)
            if unit is not None and key == KEY.VOLUMETRIC:
                unit = max(unit / divisor, _weight(item) or 0)
        else:  # valeur : prix de vente figé de la ligne
            unit = Decimal(item.unit_price_xof)
        if not unit:
            missing.append(item.product_name)
            continue
        weights[item] = Decimal(unit) * quantity
    if missing:
        what = {KEY.WEIGHT: "le poids", KEY.VOLUME: "les dimensions", KEY.VOLUMETRIC: "les dimensions"}
        raise FinanceError(
            f"Clé impossible : il manque {what.get(key, 'la valeur')} de {', '.join(sorted(set(missing)))}. "
            "Complétez la fiche ou choisissez une autre clé."
        )
    return weights


def split(amount: int, weights: dict) -> dict:
    """Répartit `amount` FCFA selon `weights`, en entiers dont la somme vaut exactement `amount`.

    Méthode du plus fort reste : chaque part reçoit sa partie entière, puis les francs restants
    vont aux plus gros restes (à égalité, à la ligne la plus ancienne).
    """
    total = sum(weights.values())
    if not weights or total <= 0:
        raise FinanceError("Rien à répartir : aucune ligne n'a de poids pour cette clé.")
    exact = {item: Decimal(amount) * w / total for item, w in weights.items()}
    shares = {item: int(value) for item, value in exact.items()}
    left = amount - sum(shares.values())
    order = sorted(exact, key=lambda item: (-(exact[item] - shares[item]), item.pk))
    for item in order[:left]:
        shares[item] += 1
    return shares


def _manual_shares(amount: int, served: dict, manual: dict) -> dict:
    shares = {}
    by_pk = {item.pk: item for item in served}
    for pk, value in (manual or {}).items():
        if pk not in by_pk:
            raise FinanceError("Une part vise une ligne que ce lot ne sert pas.")
        try:
            share = int(value)
        except (TypeError, ValueError):
            raise FinanceError("Chaque part se saisit en FCFA entiers.") from None
        if share < 0:
            raise FinanceError("Une part ne peut pas être négative.")
        if share:
            shares[by_pk[pk]] = share
    if sum(shares.values()) != amount:
        raise FinanceError(
            f"Les parts font {sum(shares.values())} FCFA pour une dépense de {amount} FCFA : "
            "la somme doit être égale, au franc près."
        )
    return shares


# --- Saisie, répartition, suppression -----------------------------------------------------------


def _int_amount(value) -> int:
    try:
        number = Decimal(str(value).replace(" ", "").replace("\xa0", "").replace(" ", ""))
    except (InvalidOperation, AttributeError):
        number = None
    if number is None or number != number.to_integral_value() or number <= 0:
        raise FinanceError("Indiquez le montant en FCFA entiers, supérieur à 0, par exemple 45000.")
    return int(number)


def _check_proof(upload):
    if upload is None:
        raise FinanceError("Joignez le justificatif (facture, reçu ou bordereau).")
    extension = upload.name.rsplit(".", 1)[-1].lower() if "." in upload.name else ""
    if extension not in ("pdf", "jpg", "jpeg", "png", "webp"):
        raise FinanceError("Justificatif en PDF, JPG, PNG ou WebP.")
    if upload.size > MAX_PROOF_BYTES:
        raise FinanceError("Justificatif trop lourd : 10 Mo au plus.")


@transaction.atomic
def record_expense(by, *, lot, kind, label, amount_xof, paid_on, key, proof, manual=None) -> Expense:
    """Saisit une dépense et la répartit tout de suite si le lot sert déjà des lignes."""
    lot = _lock_lot(lot)
    _check_open(lot)
    if kind not in kinds_for(lot):
        allowed = ", ".join(str(K(k).label).lower() for k in kinds_for(lot))
        raise FinanceError(f"Sur ce lot, une dépense est l'une de : {allowed}.")
    if key not in KEY.values:
        raise FinanceError("Choisissez la clé de répartition.")
    label = (label or "").strip()
    if not label:
        raise FinanceError("Indiquez un libellé, par exemple « Facture transitaire n° 118 ».")
    if paid_on is None:
        raise FinanceError("Indiquez la date du paiement.")
    if paid_on > timezone.localdate():
        raise FinanceError("La date du paiement ne peut pas être dans le futur.")
    amount = _int_amount(amount_xof)
    _check_proof(proof)
    expense = Expense.objects.create(
        **_lot_fields(lot),
        kind=kind,
        label=label[:200],
        amount_xof=amount,
        paid_on=paid_on,
        key=key,
        proof=proof,
        created_by=by,
    )
    journal.record(
        journal.Action.FINANCE,
        actor=by,
        obj=expense,
        changes={"montant": [None, amount], "nature": [None, kind], "lot": [None, str(lot)]},
        note="Dépense saisie",
    )
    if served_lines(lot) and (key != KEY.MANUAL or manual):
        _allocate(expense, by, lot, manual)
    return expense


def _allocate(expense, by, lot, manual=None):
    served = served_lines(lot)
    if not served:
        raise FinanceError(
            "Rien à répartir pour l'instant : la mission doit être achetée, ou l'expédition réceptionnée."
        )
    if expense.key == KEY.MANUAL:
        shares = _manual_shares(expense.amount_xof, served, manual)
    else:
        shares = split(expense.amount_xof, basis(expense.key, served))
    expense.allocations.all().delete()
    ExpenseAllocation.objects.bulk_create(
        [
            ExpenseAllocation(expense=expense, order_item=item, amount_xof=share)
            for item, share in shares.items()
        ]
    )
    if sum(shares.values()) != expense.amount_xof:  # au franc près, toujours (rollback sinon)
        raise FinanceError("La répartition ne tombe pas juste au franc près : rien n'a été enregistré.")
    expense.allocated_at = timezone.now()
    expense.save(update_fields=["allocated_at"])
    journal.record(
        journal.Action.FINANCE,
        actor=by,
        obj=expense,
        changes={"repartition": [None, expense.key]},
        note=f"Répartie sur {len(shares)} ligne(s)",
    )


@transaction.atomic
def allocate(expense, by, manual=None, key=None) -> Expense:
    """(Re)répartit une dépense, éventuellement avec une autre clé."""
    lot = _lock_lot(expense.lot)
    _check_open(lot)
    expense = Expense.objects.select_for_update().get(pk=expense.pk)
    if key is not None:
        if key not in KEY.values:
            raise FinanceError("Choisissez la clé de répartition.")
        expense.key = key
        expense.save(update_fields=["key"])
    _allocate(expense, by, lot, manual)
    return expense


@transaction.atomic
def delete_expense(expense, by, reason):
    lot = _lock_lot(expense.lot)
    _check_open(lot)
    if not (reason or "").strip():
        raise FinanceError("Indiquez pourquoi cette dépense est supprimée.")
    expense = Expense.objects.select_for_update().get(pk=expense.pk)
    journal.record(
        journal.Action.FINANCE,
        actor=by,
        obj=expense,
        changes={"montant": [expense.amount_xof, None]},
        note=f"Dépense supprimée : {reason.strip()}",
    )
    proof = expense.proof
    expense.delete()
    transaction.on_commit(lambda: proof.delete(save=False))


# --- Prévu, réel, écart -------------------------------------------------------------------------


def _forecast_unit(item) -> dict:
    """Postes prévus pour une unité, d'après le détail figé de la ligne (RG-PRX-06)."""
    postes = {p["code"]: Decimal(p["xof"]) for p in (item.pricing_detail or {}).get("postes", [])}
    return postes


def _round(value) -> int:
    return int(Decimal(value).quantize(UNIT, rounding=ROUND_HALF_UP))


def _empty():
    return {code: Decimal(0) for code in COST_POSTES}


def lot_report(lot) -> dict:
    """Prévu et réel du lot, poste par poste, sur les lignes qu'il sert."""
    served = served_lines(lot)
    postes = [k for k in kinds_for(lot) if k != K.OTHER]
    forecast = defaultdict(Decimal)
    for item, quantity in served.items():
        unit = _forecast_unit(item)
        for code in postes:
            forecast[code] += unit.get(code, Decimal(0)) * quantity
    real = defaultdict(int)
    expenses = list(Expense.objects.filter(**_lot_fields(lot)).select_related("created_by"))
    for expense in expenses:
        real[expense.kind] += expense.amount_xof
    rows = []
    for code in [*postes, K.OTHER]:
        f = _round(forecast[code]) if code != K.OTHER else 0
        r = real[code]
        if code == K.OTHER and not r:
            continue
        covered = r > 0
        rows.append(
            {
                "code": code,
                "label": K(code).label,
                "forecast": f,
                "real": r if covered else None,
                "gap": (r - f) if covered else None,
            }
        )
    gap = sum(row["gap"] for row in rows if row["gap"] is not None)
    margin_forecast = _round(sum(_forecast_unit(i).get("margin", 0) * q for i, q in served.items()))
    return {
        "lot": lot,
        "served": served,
        "expenses": expenses,
        "rows": rows,
        "forecast": sum(row["forecast"] for row in rows),
        "real": sum(row["real"] or 0 for row in rows),
        "gap": gap,
        "margin_forecast": margin_forecast,
        "margin_real": margin_forecast - gap,
        "to_allocate": [e for e in expenses if e.allocated_at is None],
        "closure": closure(lot),
    }


def item_results(items) -> list[dict]:
    """Par ligne de commande : chiffre d'affaires, coût prévu, coût réel, écart, marge réelle."""
    items = list(items)
    real = defaultdict(lambda: defaultdict(int))
    for share in ExpenseAllocation.objects.filter(order_item__in=items).select_related("expense"):
        real[share.order_item_id][share.expense.kind] += share.amount_xof
    results = []
    for item in items:
        unit = _forecast_unit(item)
        forecast = {code: unit.get(code, Decimal(0)) * item.quantity for code in COST_POSTES}
        spent = real[item.pk]
        gap = Decimal(0)
        for code, amount in spent.items():
            gap += amount - (forecast.get(code, Decimal(0)) if code != K.OTHER else 0)
        cost_forecast = _round(sum(forecast.values()))
        margin_forecast = _round(unit.get("margin", Decimal(0)) * item.quantity)
        results.append(
            {
                "item": item,
                "revenue": item.unit_price_xof * item.quantity,
                "cost_forecast": cost_forecast,
                "real_covered": sum(spent.values()),
                "gap": _round(gap),
                "cost_real": cost_forecast + _round(gap),
                "margin_forecast": margin_forecast,
                "margin_real": margin_forecast - _round(gap),
                "has_detail": bool(unit),
            }
        )
    return results


def lots_of(item) -> tuple[list, list]:
    missions = list(
        PurchaseMission.objects.filter(lines__allocations__order_item=item).exclude(
            status__in=(PurchaseMission.Status.CANCELLED, PurchaseMission.Status.REFUSED)
        )
    )
    shipments = list(Shipment.objects.filter(parcels__items__allocations__order_item=item).distinct())
    return missions, shipments


def is_final(item) -> bool:
    """Résultat définitif : au moins une mission et une expédition, toutes clôturées."""
    missions, shipments = lots_of(item)
    if not missions or not shipments:
        return False
    return all(closure(lot) for lot in [*missions, *shipments])


def summarize(results) -> dict:
    keys = ("revenue", "cost_forecast", "cost_real", "gap", "margin_forecast", "margin_real")
    return {k: sum(r[k] for r in results) for k in keys}


@transaction.atomic
def close_lot(lot, by) -> LotClosure:
    """Clôture (droit de validation) : toutes les dépenses réparties, résultat figé."""
    lot = _lock_lot(lot)
    _check_open(lot)
    expenses = Expense.objects.filter(**_lot_fields(lot))
    if not expenses.exists():
        raise FinanceError("Aucune dépense saisie : saisissez les dépenses réelles avant de clôturer.")
    if expenses.filter(allocated_at__isnull=True).exists():
        raise FinanceError("Des dépenses ne sont pas encore réparties : répartissez-les avant de clôturer.")
    total = expenses.aggregate(total=Sum("amount_xof"))["total"]
    allocated = ExpenseAllocation.objects.filter(expense__in=expenses).aggregate(total=Sum("amount_xof"))[
        "total"
    ]
    if total != allocated:  # garde-fou : ne devrait jamais arriver
        raise FinanceError("La somme répartie diffère des dépenses : répartissez de nouveau.")
    report = lot_report(lot)
    result = {
        "expenses_xof": total,
        "forecast_xof": report["forecast"],
        "gap_xof": report["gap"],
        "margin_forecast_xof": report["margin_forecast"],
        "margin_real_xof": report["margin_real"],
        "rows": [{k: row[k] for k in ("code", "forecast", "real", "gap")} for row in report["rows"]],
    }
    done = LotClosure.objects.create(**_lot_fields(lot), result=result, closed_by=by)
    journal.record(
        journal.Action.FINANCE,
        actor=by,
        obj=lot,
        changes={"cloture": [None, result["margin_real_xof"]]},
        note=f"Lot clôturé : {total} FCFA de dépenses, écart {result['gap_xof']} FCFA",
    )
    return done
