from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.achats import services as missions
from apps.achats.tests.conftest import (  # noqa: F401  (fixtures)
    make_product,
    other_supplier,
    paid_order,
    pricing_params,
    product,
    supplier,
    team,
    tomorrow,
)
from apps.comptes.groupes import LOGISTIQUE
from apps.comptes.tests.outils import entreprise
from apps.expeditions import services

S = services.S


def photo(name="colis.jpg"):
    return SimpleUploadedFile(name, b"\xff\xd8\xff")


@pytest.fixture
def logistics(db):
    return entreprise("+22670400001", LOGISTIQUE, email="logistique@agence.test")


def bought_mission(by, seller, deadline, quantities=None):
    """Mission envoyée, acceptée, achetée (toutes les quantités, sauf `quantities`)."""
    (mission,), _ = missions.propose_missions(by)
    missions.update_draft(mission, by, instructions="", deadline=deadline)
    missions.send_mission(mission, by)
    missions.accept_mission(mission, seller)
    for line in mission.lines.all():
        missions.report_price(line, seller, line.reference_price_cny)
    missions.add_proof(mission, seller, "invoice", SimpleUploadedFile("f.pdf", b"%PDF"))
    missions.add_proof(mission, seller, "photo", photo())
    quantities = quantities or {line.pk: line.quantity for line in mission.lines.all()}
    return missions.confirm_purchase(mission, seller, quantities)


def pack(seller, line, quantity, weight="5"):
    parcel = services.create_parcel(
        seller,
        supplier=seller,
        quantities={line.pk: quantity},
        weight_kg=Decimal(weight),
        length_cm=40,
        width_cm=30,
        height_cm=20,
    )
    services.add_parcel_photo(parcel, seller, photo())
    return parcel


def ship_and_clear(by, parcels, mode="air"):
    shipment = services.create_shipment(by, mode=mode)
    services.add_parcels(shipment, parcels, by)
    for status in (S.SHIPPED, S.IN_TRANSIT, S.ARRIVED, S.IN_CUSTOMS):
        services.advance(shipment, status, by)
    services.declare_customs(shipment, by, reference="DEC-2027-001", duties_xof=45_000)
    services.advance(shipment, S.CLEARED, by)
    return shipment
