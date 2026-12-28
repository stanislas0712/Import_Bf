"""Lot 5 : missions d'achat, séparées des commandes (cahier v2, § 6).

Critère d'acceptation : 5 commandes du même produit donnent une seule mission ; une rupture
partielle ouvre un dossier.
"""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.achats import services
from apps.achats.models import MissionAllocation, MissionLine, PurchaseMission, PurchaseProof, StockoutCase
from apps.backoffice.models import PricingSettings
from apps.commandes.models import Order, SalesBatch
from apps.journal.models import AuditLog

from .conftest import make_product, paid_order

S = PurchaseMission.Status
OS = Order.Status


def _proofs(mission, supplier):
    services.add_proof(mission, supplier, "invoice", SimpleUploadedFile("facture.pdf", b"%PDF-1.4"))
    services.add_proof(mission, supplier, "photo", SimpleUploadedFile("achat.jpg", b"\xff\xd8\xff"))


def _sent(team, tomorrow, batch=None):
    (mission,), _ = services.propose_missions(team, batch)
    services.update_draft(mission, team, instructions="Emballage individuel", deadline=tomorrow)
    return services.send_mission(mission, team)


def _bought(team, supplier, tomorrow, quantities=None, price="20"):
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    for line in mission.lines.all():
        services.report_price(line, supplier, Decimal(price))
    _proofs(mission, supplier)
    quantities = quantities or {line.pk: line.quantity for line in mission.lines.all()}
    return services.confirm_purchase(mission, supplier, quantities)


# --- Critère d'acceptation ------------------------------------------------------------------


def test_five_orders_of_the_same_product_give_one_mission(team, product, variant):
    """RG-CMD-03 : regroupement par fournisseur et par variante."""
    orders = [paid_order(product, 2, variant=variant) for _ in range(5)]
    missions, skipped = services.propose_missions(team)
    assert len(missions) == 1 and not skipped
    mission = missions[0]
    line = mission.lines.get()
    assert (line.product, line.variant, line.quantity) == (product, variant, 10)
    assert line.reference_price_cny == Decimal("20.00")
    assert sorted(a.order_item.order_id for a in line.allocations.all()) == sorted(o.pk for o in orders)
    assert mission.status == S.DRAFT
    # Proposer de nouveau ne double rien : tout est déjà confié à une mission.
    assert services.propose_missions(team) == ([], [])


def test_partial_purchase_opens_a_stockout_case(team, supplier, product, tomorrow):
    """RG-MIS-04 : 8 achetées sur 10 → dossier de rupture de 2 pour la commande payée la dernière."""
    now = timezone.now()
    first = paid_order(product, 5, when=now - timedelta(hours=2))
    last = paid_order(product, 5, when=now - timedelta(hours=1))
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    line = mission.lines.get()
    services.report_price(line, supplier, Decimal("20"))
    _proofs(mission, supplier)
    services.confirm_purchase(mission, supplier, {line.pk: 8})
    case = StockoutCase.objects.get()
    assert (case.order_item.order, case.quantity, case.status) == (last, 2, "open")
    assert case.amount_xof == 6_000
    first.refresh_from_db()
    last.refresh_from_db()
    assert first.status == OS.PROCESSING  # E3 : l'achat fait ne change plus le statut de commande
    assert last.status == OS.PROCESSING  # le reste de sa commande suit son cours


# --- RG-CMD-02 : seulement des lignes payées -----------------------------------------------


def test_unpaid_orders_never_enter_a_mission(team, product):
    paid_order(product, 3, status=OS.PENDING_PAYMENT)
    paid_order(product, 3, status=OS.CANCELLED)
    assert services.propose_missions(team) == ([], [])


def test_mission_is_refused_if_an_order_is_no_longer_paid(team, product, tomorrow):
    order = paid_order(product, 2)
    (mission,), _ = services.propose_missions(team)
    services.update_draft(mission, team, instructions="", deadline=tomorrow)
    Order.objects.filter(pk=order.pk).update(status=OS.REFUNDING)
    with pytest.raises(services.MissionError, match="plus payée"):
        services.send_mission(mission, team)


def test_one_mission_per_supplier(team, supplier, other_supplier, product, pricing_params):
    other = make_product(other_supplier, name="Câble")
    paid_order(product, 1)
    paid_order(other, 1)
    missions, _ = services.propose_missions(team)
    assert {m.supplier for m in missions} == {supplier, other_supplier}


def test_product_of_an_inactive_supplier_is_left_aside(team, supplier, product):
    order = paid_order(product, 1)
    supplier.is_active = False
    supplier.save(update_fields=["is_active"])
    missions, skipped = services.propose_missions(team)
    assert missions == [] and [item.order for item in skipped] == [order]


# --- Brouillon et envoi ---------------------------------------------------------------------


def test_draft_quantity_cannot_drop_below_what_clients_paid(team, product):
    paid_order(product, 4)
    (mission,), _ = services.propose_missions(team)
    line = mission.lines.get()
    with pytest.raises(services.MissionError, match="Au moins 4"):
        services.update_line(line, team, quantity=3, reference_price_cny=Decimal("20"))
    services.update_line(line, team, quantity=6, reference_price_cny=Decimal("19.50"))  # stock en plus
    line.refresh_from_db()
    assert (line.quantity, line.reference_price_cny) == (6, Decimal("19.50"))


def test_removed_line_goes_back_to_buy(team, product):
    paid_order(product, 2)
    (mission,), _ = services.propose_missions(team)
    services.remove_line(mission.lines.get(), team)
    assert len(services.items_to_buy()) == 1


def test_mission_needs_a_deadline_to_be_sent(team, product):
    paid_order(product, 2)
    (mission,), _ = services.propose_missions(team)
    with pytest.raises(services.MissionError, match="date limite"):
        services.send_mission(mission, team)


def test_sent_mission_is_no_longer_editable(team, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    with pytest.raises(services.MissionError, match="brouillon"):
        services.update_draft(mission, team, instructions="x", deadline=tomorrow)
    assert [e.to_status for e in mission.events.all()] == [S.DRAFT, S.SENT]  # RG-CMD-06
    assert AuditLog.objects.filter(action="mission", object_id=str(mission.pk)).exists()


def test_acceptance_moves_orders_to_processing(team, supplier, product, tomorrow):
    order = paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    order.refresh_from_db()
    assert order.status == OS.PROCESSING  # E3 : « En traitement »


def test_supplier_can_only_act_on_his_missions(team, other_supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    with pytest.raises(services.MissionError, match="pas la vôtre"):
        services.accept_mission(mission, other_supplier)


def test_refused_mission_puts_quantities_back(team, supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    with pytest.raises(services.MissionError, match="pourquoi"):
        services.refuse_mission(mission, supplier, "")
    services.refuse_mission(mission, supplier, "Usine fermée")
    assert len(services.items_to_buy()) == 1
    missions, _ = services.propose_missions(team)
    assert len(missions) == 1


def test_cancelled_accepted_mission_returns_orders_to_paid(team, supplier, product, tomorrow):
    order = paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    services.cancel_mission(mission, team, "Fournisseur injoignable")
    order.refresh_from_db()
    assert order.status == OS.PAID and len(services.items_to_buy()) == 1


# --- RG-MIS-02 : prix réel au-delà de la tolérance ------------------------------------------


def test_price_within_tolerance_needs_no_approval(team, supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    line = services.report_price(mission.lines.get(), supplier, Decimal("20.60"))  # +3 %
    assert line.price_review == ""


def test_price_above_tolerance_waits_for_the_company(team, supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    line = services.report_price(mission.lines.get(), supplier, Decimal("20.61"))
    assert line.price_review == MissionLine.PriceReview.PENDING
    _proofs(mission, supplier)
    with pytest.raises(services.MissionError, match="attendez l'accord"):
        services.confirm_purchase(mission, supplier, {line.pk: 2})
    with pytest.raises(services.MissionError, match="motif"):
        services.review_price(line, team, approve=False)
    services.review_price(line, team, approve=True)
    services.confirm_purchase(mission, supplier, {line.pk: 2})
    line.refresh_from_db()
    assert line.quantity_purchased == 2


def test_tolerance_is_a_parameter(team, supplier, product, tomorrow):
    current = PricingSettings.current()
    current.pk = None
    current.mission_price_tolerance = Decimal("0.10")
    current.save()
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    assert services.report_price(mission.lines.get(), supplier, Decimal("22")).price_review == ""


def test_refused_price_forbids_the_purchase(team, supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    line = services.report_price(mission.lines.get(), supplier, Decimal("30"))
    services.review_price(line, team, approve=False, note="Trop cher, cherchez ailleurs")
    _proofs(mission, supplier)
    with pytest.raises(services.MissionError, match="refusé"):
        services.confirm_purchase(mission, supplier, {line.pk: 2})


# --- RG-MIS-03 : preuves --------------------------------------------------------------------


def test_purchase_needs_an_invoice_and_a_photo(team, supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    line = services.report_price(mission.lines.get(), supplier, Decimal("20"))
    services.add_proof(mission, supplier, "photo", SimpleUploadedFile("a.jpg", b"\xff\xd8\xff"))
    with pytest.raises(services.MissionError, match="facture"):
        services.confirm_purchase(mission, supplier, {line.pk: 2})
    services.add_proof(mission, supplier, "invoice", SimpleUploadedFile("recu.png", b"\x89PNG"))
    services.confirm_purchase(mission, supplier, {line.pk: 2})


def test_proof_format_and_size_are_checked(team, supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    with pytest.raises(services.MissionError, match="Format refusé"):
        services.add_proof(mission, supplier, "photo", SimpleUploadedFile("a.exe", b"MZ"))
    big = SimpleUploadedFile("a.jpg", b"0" * (10 * 1024 * 1024 + 1))
    with pytest.raises(services.MissionError, match="trop lourd"):
        services.add_proof(mission, supplier, "photo", big)


def test_proofs_are_stored_privately(team, supplier, product, tomorrow):
    from django.core.files.storage import storages

    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    proof = services.add_proof(mission, supplier, "invoice", SimpleUploadedFile("f.pdf", b"%PDF"))
    assert proof.file.storage is storages["private"]


# --- Rupture, commandes et suite de la mission ----------------------------------------------


def test_nothing_bought_makes_the_order_unavailable(team, supplier, product, tomorrow):
    order = paid_order(product, 3)
    mission = _bought(team, supplier, tomorrow, quantities=None)
    assert mission.status == S.PURCHASED
    other = paid_order(product, 2)
    mission = _sent(team, tomorrow)
    services.accept_mission(mission, supplier)
    services.confirm_purchase(mission, supplier, {mission.lines.get().pk: 0})
    order.refresh_from_db()
    other.refresh_from_db()
    assert order.status == OS.PROCESSING and other.status == OS.UNAVAILABLE
    assert StockoutCase.objects.get().quantity == 2


def test_extra_stock_absorbs_the_shortfall_first(team, supplier, product, tomorrow):
    paid_order(product, 4)
    (mission,), _ = services.propose_missions(team)
    line = mission.lines.get()
    services.update_line(line, team, quantity=6, reference_price_cny=Decimal("20"))
    services.update_draft(mission, team, instructions="", deadline=tomorrow)
    services.send_mission(mission, team)
    services.accept_mission(mission, supplier)
    services.report_price(line, supplier, Decimal("20"))
    _proofs(mission, supplier)
    services.confirm_purchase(mission, supplier, {line.pk: 5})
    assert not StockoutCase.objects.exists()


def test_order_split_over_two_missions_waits_for_both(
    team, supplier, other_supplier, product, pricing_params, tomorrow
):
    other = make_product(other_supplier, name="Câble")
    order = paid_order(product, 1)
    from apps.commandes.models import OrderItem

    OrderItem.objects.create(
        order=order, product=other, product_name="Câble", unit_price_xof=3_000, quantity=1
    )
    missions, _ = services.propose_missions(team)
    by_supplier = {m.supplier: m for m in missions}
    for mission in missions:
        services.update_draft(mission, team, instructions="", deadline=tomorrow)
        services.send_mission(mission, team)
    for who in (supplier, other_supplier):
        services.accept_mission(by_supplier[who], who)
    first = by_supplier[supplier]
    services.report_price(first.lines.get(), supplier, Decimal("20"))
    _proofs(first, supplier)
    services.confirm_purchase(first, supplier, {first.lines.get().pk: 1})
    order.refresh_from_db()
    assert order.status == OS.PROCESSING  # l'autre mission n'a pas encore acheté


def test_mission_goes_to_the_carrier_then_closes(team, supplier, product, tomorrow):
    paid_order(product, 2)
    mission = _bought(team, supplier, tomorrow)
    services.mark_preparing(mission, supplier)
    services.hand_over(mission, supplier, "Remis au transitaire de Canton")
    with pytest.raises(services.MissionError):
        services.mark_preparing(mission, supplier)
    services.close_mission(mission, team)
    mission.refresh_from_db()
    assert mission.status == S.CLOSED


def test_allocated_quantity_never_exceeds_the_ordered_quantity(team, product):
    order = paid_order(product, 3)
    services.propose_missions(team)
    services.propose_missions(team)
    item = order.items.get()
    total = sum(a.quantity for a in MissionAllocation.objects.filter(order_item=item))
    assert total == item.quantity == 3


def test_mission_shows_no_client_data(team, product, tomorrow):
    """RG-MIS-01 : la mission et ses lignes ne portent que produits, quantités, prix, consignes."""
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    fields = {f.name for f in PurchaseMission._meta.get_fields()} | {
        f.name for f in MissionLine._meta.get_fields()
    }
    assert not fields & {"client", "contact_name", "contact_phone", "address", "price_xof", "unit_price_xof"}
    assert mission.lines.get().product_label == "Coque (origine)"


# --- RG-CMD-01 : lots de vente ----------------------------------------------------------------


def test_paid_order_joins_the_open_batch(team, product):
    from apps.commandes import services as orders

    batch = services.open_batch("Lot de janvier", timezone.now() + timedelta(days=7), team)
    with pytest.raises(services.MissionError, match="déjà ouvert"):
        services.open_batch("Autre", timezone.now() + timedelta(days=7), team)
    order = paid_order(product, 2, status=OS.PENDING_PAYMENT)
    orders.change_status(order, OS.PAID)
    order.refresh_from_db()
    assert order.batch == batch and batch.order_count == 1


def test_batch_closes_on_its_date_and_missions_are_proposed_for_it(team, product, tomorrow):
    from apps.commandes import services as orders

    batch = services.open_batch("Lot de février", timezone.now() + timedelta(hours=1), team)
    order = paid_order(product, 2, status=OS.PENDING_PAYMENT)
    orders.change_status(order, OS.PAID)
    paid_order(product, 1)  # payée hors lot
    assert services.close_due_batches() == 0
    assert services.close_due_batches(timezone.now() + timedelta(hours=2)) == 1
    batch.refresh_from_db()
    assert batch.status == SalesBatch.Status.CLOSED
    (mission,), _ = services.propose_missions(team, batch)
    assert mission.batch == batch and mission.lines.get().quantity == 2


def test_overdue_missions_are_listed(team, product, tomorrow):
    paid_order(product, 2)
    mission = _sent(team, tomorrow)
    assert not services.overdue_missions().exists()
    assert list(services.overdue_missions(tomorrow + timedelta(days=1))) == [mission]


def test_proof_kinds_are_known():
    assert set(PurchaseProof.EXTENSIONS) == set(PurchaseProof.Kind.values)
