"""Lot 6 : colis, expéditions, douane, réception, livraisons (cahier v2, § 6).

Critère d'acceptation : une commande en deux colis se suit et se livre en deux fois.
"""

from decimal import Decimal

import pytest

from apps.achats import services as missions
from apps.achats.models import PurchaseMission
from apps.commandes.models import Order
from apps.expeditions import livraisons, services
from apps.expeditions.models import Delivery, Parcel, ReceivedAllocation
from apps.journal.models import AuditLog

from .conftest import bought_mission, make_product, pack, paid_order, photo, ship_and_clear

S = services.S
OS = Order.Status


@pytest.fixture
def codes(monkeypatch):
    """Codes de remise envoyés, par livraison (le SMS réel est testé dans test_livraisons)."""
    sent = {}
    monkeypatch.setattr(
        "apps.notifications.services.send_delivery_code",
        lambda delivery, code: sent.__setitem__(delivery.pk, code),
    )
    return sent


# --- Critère d'acceptation -----------------------------------------------------------------------


def test_order_in_two_parcels_is_tracked_and_delivered_twice(
    client, team, supplier, product, tomorrow, codes
):
    order = paid_order(product, 4)
    mission = bought_mission(team, supplier, tomorrow)
    line = mission.lines.get()
    first, second = pack(supplier, line, 2), pack(supplier, line, 2)
    order.refresh_from_db()
    assert order.status == OS.PROCESSING

    # Premier colis : expédié, dédouané, reçu ; livraison partielle (RG-CMD-04).
    result = services.receive_shipment(ship_and_clear(team, [first]), team, received_parcels=[first.pk])
    order.refresh_from_db()
    assert result["orders"] == [order.pk] and order.status == OS.PROCESSING
    delivery_1 = livraisons.create_delivery(order, team)
    assert delivery_1.items.get().quantity == 2
    livraisons.confirm(delivery_1, codes[delivery_1.pk], team)
    order.refresh_from_db()
    assert order.status == OS.PROCESSING  # la moitié reste à venir

    # Client : frise simplifiée et détail par colis et par livraison.
    client.force_login(order.client)
    page = client.get(f"/compte/commandes/{order.number}/").content.decode()
    assert first.number in page and second.number in page and delivery_1.number in page
    assert "Réceptionné" in page and "En préparation en Chine" in page

    # Second colis : la commande est complète, puis livrée en seconde fois.
    services.receive_shipment(ship_and_clear(team, [second], mode="sea"), team, received_parcels=[second.pk])
    order.refresh_from_db()
    assert order.status == OS.AWAITING_DELIVERY
    delivery_2 = livraisons.create_delivery(order, team)
    livraisons.confirm(delivery_2, codes[delivery_2.pk], team)
    order.refresh_from_db()
    assert order.status == OS.DELIVERED
    assert order.deliveries.filter(status=Delivery.Status.DELIVERED).count() == 2
    assert codes[delivery_1.pk] != codes[delivery_2.pk] or delivery_1.code_hash != delivery_2.code_hash


# --- Colis (RG-EXP-01) ---------------------------------------------------------------------------


def test_never_pack_more_than_bought(team, supplier, product, tomorrow):
    """§ 9 : la quantité mise en colis ne dépasse jamais la quantité achetée."""
    paid_order(product, 5)
    mission = bought_mission(team, supplier, tomorrow)
    line = mission.lines.get()
    pack(supplier, line, 3)
    with pytest.raises(services.ShipmentError, match="2 pièce"):
        pack(supplier, line, 3)
    assert services.packable(line) == 2


def test_parcel_needs_weight_and_dimensions(team, supplier, product, tomorrow):
    paid_order(product, 2)
    line = bought_mission(team, supplier, tomorrow).lines.get()
    with pytest.raises(services.ShipmentError, match="poids"):
        services.create_parcel(
            supplier,
            supplier=supplier,
            quantities={line.pk: 1},
            weight_kg="0",
            length_cm=1,
            width_cm=1,
            height_cm=1,
        )
    with pytest.raises(services.ShipmentError, match="dimensions"):
        services.create_parcel(
            supplier,
            supplier=supplier,
            quantities={line.pk: 1},
            weight_kg="2,5",
            length_cm=0,
            width_cm=1,
            height_cm=1,
        )


def test_only_bought_missions_can_be_packed(team, supplier, product, tomorrow):
    paid_order(product, 2)
    (mission,), _ = missions.propose_missions(team)
    with pytest.raises(services.ShipmentError, match="pas achetée"):
        services.create_parcel(
            supplier,
            supplier=supplier,
            quantities={mission.lines.get().pk: 1},
            weight_kg="1",
            length_cm=1,
            width_cm=1,
            height_cm=1,
        )


def test_supplier_cannot_pack_another_suppliers_line(team, supplier, other_supplier, product, tomorrow):
    paid_order(product, 2)
    line = bought_mission(team, supplier, tomorrow).lines.get()
    with pytest.raises(services.ShipmentError):
        pack(other_supplier, line, 1)


def test_parcel_without_photo_cannot_be_shipped(team, supplier, product, tomorrow):
    paid_order(product, 2)
    line = bought_mission(team, supplier, tomorrow).lines.get()
    parcel = services.create_parcel(
        supplier,
        supplier=supplier,
        quantities={line.pk: 2},
        weight_kg="1",
        length_cm=1,
        width_cm=1,
        height_cm=1,
    )
    shipment = services.create_shipment(team, mode="air")
    with pytest.raises(services.ShipmentError, match="photo"):
        services.add_parcels(shipment, [parcel], team)
    with pytest.raises(services.ShipmentError, match="format"):
        services.add_parcel_photo(parcel, supplier, photo("colis.exe"))


# --- Expédition et douane (RG-EXP-02) ------------------------------------------------------------


def test_one_shipment_carries_parcels_of_several_suppliers_and_orders(
    team, supplier, other_supplier, product, pricing_params, tomorrow
):
    other = make_product(other_supplier, name="Câble")
    paid_order(product, 1)
    paid_order(other, 1)
    created, _ = missions.propose_missions(team)
    for mission in created:
        missions.update_draft(mission, team, instructions="", deadline=tomorrow)
        missions.send_mission(mission, team)
        missions.accept_mission(mission, mission.supplier)
        line = mission.lines.get()
        missions.report_price(line, mission.supplier, line.reference_price_cny)
        missions.add_proof(mission, mission.supplier, "invoice", photo("f.jpg"))
        missions.add_proof(mission, mission.supplier, "photo", photo())
        missions.confirm_purchase(mission, mission.supplier, {line.pk: 1})
    parcels = [pack(m.supplier, m.lines.get(), 1) for m in PurchaseMission.objects.all()]
    shipment = ship_and_clear(team, parcels)
    assert shipment.parcels.count() == 2
    result = services.receive_shipment(shipment, team, received_parcels=[p.pk for p in parcels])
    assert len(result["ready"]) == 2


def test_shipment_steps_cannot_be_skipped(team, supplier, product, tomorrow):
    paid_order(product, 1)
    parcel = pack(supplier, bought_mission(team, supplier, tomorrow).lines.get(), 1)
    shipment = services.create_shipment(team, mode="sea")
    with pytest.raises(services.ShipmentError, match="vide"):
        services.advance(shipment, S.SHIPPED, team)
    services.add_parcels(shipment, [parcel], team)
    services.advance(shipment, S.SHIPPED, team)
    with pytest.raises(services.ShipmentError, match="Passage impossible"):
        services.advance(shipment, S.CLEARED, team)
    with pytest.raises(services.ShipmentError, match="partie"):
        services.add_parcels(shipment, [parcel], team)
    services.advance(shipment, S.ARRIVED, team)
    services.advance(shipment, S.IN_CUSTOMS, team)
    with pytest.raises(services.ShipmentError, match="déclaration"):
        services.advance(shipment, S.CLEARED, team)
    with pytest.raises(services.ShipmentError, match="pourquoi"):
        services.advance(shipment, S.BLOCKED, team)
    services.advance(shipment, S.BLOCKED, team, "Facture illisible")
    services.declare_customs(shipment, team, reference="DEC-1", duties_xof="12000")
    services.advance(shipment, S.CLEARED, team)
    assert [e.to_status for e in shipment.events.all()] == [
        S.BUILDING,
        S.SHIPPED,
        S.ARRIVED,
        S.IN_CUSTOMS,
        S.BLOCKED,
        S.CLEARED,
    ]
    assert shipment.customs.duties_xof == 12_000
    assert AuditLog.objects.filter(action="shipment", object_id=str(shipment.pk)).count() >= 5


def test_customs_duties_are_whole_fcfa(team, supplier, product, tomorrow):
    paid_order(product, 1)
    parcel = pack(supplier, bought_mission(team, supplier, tomorrow).lines.get(), 1)
    shipment = services.create_shipment(team, mode="air")
    services.add_parcels(shipment, [parcel], team)
    for status in (S.SHIPPED, S.ARRIVED):
        services.advance(shipment, status, team)
    for bad in ("12,5", "-3", ""):
        with pytest.raises(services.ShipmentError, match="FCFA"):
            services.declare_customs(shipment, team, reference="DEC", duties_xof=bad)


# --- Réception (RG-EXP-03) -----------------------------------------------------------------------


def test_reception_serves_the_first_paid_orders_first(team, supplier, product, tomorrow):
    from datetime import timedelta

    from django.utils import timezone

    now = timezone.now()
    late = paid_order(product, 3, when=now - timedelta(hours=1))
    early = paid_order(product, 3, when=now - timedelta(hours=5))
    line = bought_mission(team, supplier, tomorrow).lines.get()
    received_parcel, lost_parcel = pack(supplier, line, 4), pack(supplier, line, 2)
    shipment = ship_and_clear(team, [received_parcel, lost_parcel])
    result = services.receive_shipment(shipment, team, received_parcels=[received_parcel.pk])
    assert result["missing"] == [lost_parcel.number]
    lost_parcel.refresh_from_db()
    assert lost_parcel.status == Parcel.Status.MISSING
    assert services.received(early.items.get()) == 3  # payée la première : servie entièrement
    assert services.received(late.items.get()) == 1
    early.refresh_from_db()
    late.refresh_from_db()
    assert early.status == OS.AWAITING_DELIVERY and late.status == OS.PROCESSING
    shipment.refresh_from_db()
    assert shipment.status == S.RECEIVED


def test_reception_needs_customs_clearance(team, supplier, product, tomorrow):
    paid_order(product, 1)
    parcel = pack(supplier, bought_mission(team, supplier, tomorrow).lines.get(), 1)
    shipment = services.create_shipment(team, mode="air")
    services.add_parcels(shipment, [parcel], team)
    services.advance(shipment, S.SHIPPED, team)
    with pytest.raises(services.ShipmentError, match="dédouanée"):
        services.receive_shipment(shipment, team, received_parcels=[parcel.pk])


def test_partial_purchase_then_full_reception_makes_the_order_ready(team, supplier, product, tomorrow):
    """RG-CMD-04 : « tous ses articles non annulés » ; la part en rupture n'est pas attendue."""
    order = paid_order(product, 5)
    (mission,), _ = missions.propose_missions(team)
    missions.update_draft(mission, team, instructions="", deadline=tomorrow)
    missions.send_mission(mission, team)
    missions.accept_mission(mission, supplier)
    line = missions.report_price(mission.lines.get(), supplier, Decimal("20"))
    missions.add_proof(mission, supplier, "invoice", photo("f.jpg"))
    missions.add_proof(mission, supplier, "photo", photo())
    missions.confirm_purchase(mission, supplier, {line.pk: 3})  # 2 en rupture
    line.refresh_from_db()
    item = order.items.get()
    assert services.expected(item) == 3
    parcel = pack(supplier, line, 3)
    services.receive_shipment(ship_and_clear(team, [parcel]), team, received_parcels=[parcel.pk])
    order.refresh_from_db()
    assert order.status == OS.AWAITING_DELIVERY
    assert ReceivedAllocation.objects.get().quantity == 3
