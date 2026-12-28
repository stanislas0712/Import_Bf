"""Lot 7 : dépenses réelles, répartition, clôture, marges (cahier v2, § 5 « Coûts prévus et coûts réels »).

Critère d'acceptation : la somme des coûts répartis est égale aux dépenses du lot, au franc près.
"""

import random
from datetime import timedelta
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.achats import services as missions
from apps.backoffice.models import FreightRate
from apps.commandes.models import OrderItem
from apps.comptes.groupes import CATALOGUE, COMMANDES
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise, login_team
from apps.expeditions import services as shipments
from apps.finance import services
from apps.finance.models import Expense, ExpenseAllocation, LotClosure
from apps.journal.models import AuditLog

from .conftest import bought_mission, detail, make_product, pack, paid_order, photo, receipt, ship_and_clear

K, KEY = Expense.Kind, Expense.Key
TODAY = timezone.localdate()


@pytest.fixture
def received(team, supplier, product):
    """Deux commandes (3 + 1 pièces) achetées, expédiées et reçues : le lot « expédition »."""
    first, second = paid_order(product, 3), paid_order(product, 1)
    OrderItem.objects.filter(order__in=[first, second]).update(
        pricing_detail=detail(goods=1000, freight=600, duties=200, margin=500)
    )
    line = bought_mission(team, supplier, timezone.localdate() + timedelta(days=1)).lines.get()
    parcel = pack(supplier, line, 4)
    shipment = ship_and_clear(team, [parcel])
    shipments.receive_shipment(shipment, team, received_parcels=[parcel.pk])
    return shipment, first.items.get(), second.items.get()


def _expense(by, lot, amount, kind=K.FREIGHT, key=KEY.WEIGHT, **extra):
    return services.record_expense(
        by,
        lot=lot,
        kind=kind,
        label="Facture",
        amount_xof=amount,
        paid_on=TODAY,
        key=key,
        proof=receipt(),
        **extra,
    )


# --- Critère d'acceptation ----------------------------------------------------------------------


def test_allocated_sum_equals_the_expense_to_the_franc(received, accountant):
    shipment, big, small = received
    expense = _expense(accountant, shipment, 100_001)  # indivisible par 4 : le reste se place au franc
    shares = dict(
        ExpenseAllocation.objects.filter(expense=expense).values_list("order_item_id", "amount_xof")
    )
    assert shares == {big.pk: 75_001, small.pk: 25_000}
    assert sum(shares.values()) == 100_001 and expense.allocated_at is not None


@pytest.mark.parametrize("seed", range(25))
def test_split_is_always_exact(seed):
    rng = random.Random(seed)
    items = [OrderItem(pk=i) for i in range(1, rng.randint(2, 9))]
    weights = {item: Decimal(rng.randint(1, 10_000)) / 7 for item in items}
    amount = rng.randint(1, 5_000_000)
    shares = services.split(amount, weights)
    assert sum(shares.values()) == amount and all(isinstance(v, int) and v >= 0 for v in shares.values())


@pytest.mark.parametrize("key", [KEY.WEIGHT, KEY.VOLUME, KEY.VOLUMETRIC, KEY.VALUE])
def test_every_key_allocates_exactly(received, accountant, product, key):
    product.length_cm, product.width_cm, product.height_cm = 10, 10, 10
    product.save(update_fields=["length_cm", "width_cm", "height_cm"])
    shipment, big, small = received
    expense = _expense(accountant, shipment, 9_999, key=key)
    shares = {a.order_item_id: a.amount_xof for a in expense.allocations.all()}
    assert sum(shares.values()) == 9_999 and shares[big.pk] > shares[small.pk]


def test_volume_key_needs_dimensions(received, accountant):
    shipment, *_ = received
    with pytest.raises(services.FinanceError, match="dimensions de Coque"):
        _expense(accountant, shipment, 9_000, key=KEY.VOLUME)
    assert not Expense.objects.exists()  # tout ou rien


def test_volumetric_key_reads_the_air_divisor_without_inventing_it(received, accountant, product):
    product.length_cm, product.width_cm, product.height_cm = 10, 10, 10
    product.save(update_fields=["length_cm", "width_cm", "height_cm"])
    FreightRate.objects.filter(mode="air").delete()
    with pytest.raises(services.FinanceError, match="tarif de fret aérien"):
        _expense(accountant, received[0], 9_000, key=KEY.VOLUMETRIC)


def test_manual_split_must_match_to_the_franc(received, accountant):
    shipment, big, small = received
    expense = _expense(accountant, shipment, 10_000, key=KEY.MANUAL)
    assert expense.allocated_at is None  # parts à saisir
    with pytest.raises(services.FinanceError, match="au franc près"):
        services.allocate(expense, accountant, manual={big.pk: 6_000, small.pk: 3_999})
    services.allocate(expense, accountant, manual={big.pk: 6_000, small.pk: 4_000})
    assert expense.allocations.get(order_item=small).amount_xof == 4_000


# --- Lots : mission et expédition --------------------------------------------------------------


def test_mission_expense_waits_for_the_purchase_then_skips_stockouts(
    team, supplier, product, accountant, tomorrow
):
    """RG-MIS-05 : le paiement du fournisseur est une dépense de la mission ; la rupture n'est pas servie."""
    first, second = paid_order(product, 2), paid_order(product, 2)
    (mission,), _ = missions.propose_missions(team)
    missions.update_draft(mission, team, instructions="", deadline=tomorrow)
    missions.send_mission(mission, team)
    missions.accept_mission(mission, supplier)
    expense = _expense(accountant, mission, 12_000, kind=K.GOODS, key=KEY.VALUE)
    assert expense.allocated_at is None
    with pytest.raises(services.FinanceError, match="achetée"):
        services.allocate(expense, accountant)
    line = mission.lines.get()
    missions.report_price(line, supplier, line.reference_price_cny)
    missions.add_proof(mission, supplier, "invoice", receipt())
    missions.add_proof(mission, supplier, "photo", photo())
    missions.confirm_purchase(mission, supplier, {line.pk: 3})  # 1 pièce en rupture
    services.allocate(expense, accountant)
    shares = {a.order_item.order_id: a.amount_xof for a in expense.allocations.all()}
    assert shares == {first.pk: 8_000, second.pk: 4_000}  # 2 servies contre 1 : commande payée en premier


def test_kind_must_match_the_lot(received, team, supplier, accountant, product, tomorrow):
    shipment, *_ = received
    with pytest.raises(services.FinanceError, match="Sur ce lot"):
        _expense(accountant, shipment, 1_000, kind=K.GOODS)
    paid_order(product, 1)
    mission = bought_mission(team, supplier, tomorrow)
    with pytest.raises(services.FinanceError, match="Sur ce lot"):
        _expense(accountant, mission, 1_000, kind=K.FREIGHT)


@pytest.mark.parametrize("amount", ["12,5", "0", "-300", "abc", ""])
def test_amount_is_whole_fcfa(received, accountant, amount):
    with pytest.raises(services.FinanceError, match="FCFA entiers"):
        _expense(accountant, received[0], amount)


def test_proof_and_date_are_required(received, accountant):
    shipment, *_ = received
    common = {"lot": shipment, "kind": K.FREIGHT, "label": "Fret", "amount_xof": 5_000, "key": KEY.WEIGHT}
    with pytest.raises(services.FinanceError, match="justificatif"):
        services.record_expense(accountant, paid_on=TODAY, proof=None, **common)
    with pytest.raises(services.FinanceError, match="PDF"):
        services.record_expense(accountant, paid_on=TODAY, proof=receipt("facture.exe"), **common)
    with pytest.raises(services.FinanceError, match="futur"):
        services.record_expense(accountant, paid_on=TODAY + timedelta(days=1), proof=receipt(), **common)


def test_expense_belongs_to_exactly_one_lot_in_the_database(received, accountant):
    from django.db import IntegrityError, transaction

    expense = _expense(accountant, received[0], 1_000)
    with pytest.raises(IntegrityError), transaction.atomic():
        Expense.objects.filter(pk=expense.pk).update(shipment=None)


# --- Écart et marge -----------------------------------------------------------------------------


def test_lot_gap_and_real_margin(received, accountant):
    shipment, big, small = received
    _expense(accountant, shipment, 3_000)  # fret prévu : 600 × 4 = 2 400
    report = services.lot_report(shipment)
    freight = next(row for row in report["rows"] if row["code"] == K.FREIGHT)
    duties = next(row for row in report["rows"] if row["code"] == K.DUTIES)
    assert (freight["forecast"], freight["real"], freight["gap"]) == (2_400, 3_000, 600)
    assert duties["real"] is None and duties["gap"] is None  # sans dépense : on garde le prévu
    assert report["margin_forecast"] == 2_000 and report["margin_real"] == 1_400


def test_item_results_follow_the_allocations(received, accountant):
    shipment, big, small = received
    _expense(accountant, shipment, 3_000)
    results = {r["item"].pk: r for r in services.item_results([big, small])}
    assert results[big.pk]["gap"] == 450 and results[big.pk]["margin_real"] == 1_500 - 450
    assert results[small.pk]["cost_real"] == 1_800 + 150 and results[small.pk]["revenue"] == 3_000
    assert not services.is_final(big)


# --- Clôture (validation) -----------------------------------------------------------------------


def test_closing_freezes_the_lot(received, accountant):
    shipment, big, small = received
    admin = User.objects.create_superuser(phone="+22670700009", password="pw-solide-123")
    expense = _expense(accountant, shipment, 3_000, key=KEY.MANUAL)
    with pytest.raises(services.FinanceError, match="pas encore réparties"):
        services.close_lot(shipment, admin)
    services.allocate(expense, accountant, manual={big.pk: 2_000, small.pk: 1_000})
    closure = services.close_lot(shipment, admin)
    assert closure.result["expenses_xof"] == 3_000 and closure.result["gap_xof"] == 600
    with pytest.raises(services.FinanceError, match="clôturé"):
        _expense(accountant, shipment, 500)
    with pytest.raises(services.FinanceError, match="clôturé"):
        services.allocate(expense, accountant, key=KEY.WEIGHT)
    with pytest.raises(services.FinanceError, match="clôturé"):
        services.delete_expense(expense, admin, "doublon")
    assert AuditLog.objects.filter(action="finance", note__startswith="Lot clôturé").count() == 1


def test_nothing_to_close_without_expenses(received):
    admin = User.objects.create_superuser(phone="+22670700010", password="pw-solide-123")
    with pytest.raises(services.FinanceError, match="Aucune dépense"):
        services.close_lot(received[0], admin)
    assert not LotClosure.objects.exists()


def test_final_once_every_lot_is_closed(received, accountant, team):
    shipment, big, _ = received
    admin = User.objects.create_superuser(phone="+22670700011", password="pw-solide-123")
    mission = big.allocations.get().mission_line.mission
    _expense(accountant, shipment, 3_000)
    _expense(accountant, mission, 4_000, kind=K.GOODS, key=KEY.VALUE)
    services.close_lot(shipment, admin)
    assert not services.is_final(big)
    services.close_lot(mission, admin)
    assert services.is_final(big)


# --- Écrans et droits ---------------------------------------------------------------------------


def _url(lot):
    return reverse("company:finance_lot", args=["expedition", lot.pk])


def test_accountant_records_an_expense_from_the_screen(client, received, accountant):
    shipment, big, small = received
    login_team(client, accountant)
    data = {
        "kind": K.FREIGHT,
        "label": "Facture fret 118",
        "amount_xof": "4 001",
        "paid_on": TODAY.isoformat(),
    }
    response = client.post(_url(shipment), {**data, "key": KEY.WEIGHT, "proof": receipt()}, follow=True)
    page = response.content.decode().replace(" ", " ").replace("\xa0", " ")
    assert "saisie et répartie" in page and "Facture fret 118" in page
    expense = Expense.objects.get()
    assert sum(expense.allocations.values_list("amount_xof", flat=True)) == 4_001
    assert client.get(reverse("company:finance_proof", args=[expense.pk])).status_code == 200
    assert "Clôturer le lot" not in page  # le Comptable saisit (E) ; il ne clôture pas (V)
    assert client.post(reverse("company:finance_close", args=["expedition", shipment.pk])).status_code == 403
    response = client.post(
        reverse("company:finance_expense_action", args=[expense.pk]), {"action": "supprimer", "reason": "x"}
    )
    assert response.status_code == 403  # supprimer : niveau E V seulement


def test_rights_follow_the_matrix(client, received, accountant, logistics, supplier):
    shipment, *_ = received
    expense = _expense(accountant, shipment, 1_000)
    urls = [
        reverse("company:finance_expenses"),
        _url(shipment),
        reverse("company:finance_margins"),
        reverse("company:finance_proof", args=[expense.pk]),
    ]
    login_team(client, logistics)  # Logistique : lecture
    assert all(client.get(url).status_code == 200 for url in urls)
    post = {
        "kind": K.FREIGHT,
        "label": "x",
        "amount_xof": "1",
        "paid_on": TODAY.isoformat(),
        "key": KEY.WEIGHT,
    }
    assert client.post(_url(shipment), post).status_code == 403
    assert (
        client.post(
            reverse("company:finance_expense_action", args=[expense.pk]), {"action": "repartir"}
        ).status_code
        == 403
    )
    for function, phone in ((CATALOGUE, "+22670700020"), (COMMANDES, "+22670700021")):
        login_team(client, entreprise(phone, function))
        assert all(client.get(url).status_code == 403 for url in urls)
    client.force_login(supplier)  # ni marge, ni dépense pour le fournisseur (RG-ACC-02)
    assert all(client.get(url).status_code == 404 for url in urls)
    client.force_login(paid_order(make_product(supplier, name="Autre"), 1).client)
    assert all(client.get(url).status_code == 404 for url in urls)


def test_margins_screen_and_csv_export(client, received, accountant, product):
    shipment, big, _ = received
    _expense(accountant, shipment, 3_000)
    product.name = "=HYPERLINK(1)"
    product.save(update_fields=["name"])
    admin = User.objects.create_superuser(phone="+22670700012", password="pw-solide-123")
    login_team(client, admin)
    for view in ("commandes", "produits", "lots"):
        assert client.get(reverse("company:finance_margins"), {"vue": view}).status_code == 200
    page = client.get(reverse("company:finance_margins"), {"vue": "lots"}).content.decode()
    assert shipment.number in page and "Provisoire" in page
    csv_text = client.get(
        reverse("company:finance_margins"), {"vue": "produits", "format": "csv"}
    ).content.decode()
    assert "Marge réelle" in csv_text and "'=HYPERLINK(1);4;12000;7200;7800;600;2000;1400" in csv_text
