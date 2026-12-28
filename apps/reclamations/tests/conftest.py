# ruff: noqa: F811  (fixtures importées, reprises en paramètres)

import re

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.commandes import factures
from apps.commandes.models import Order
from apps.comptes.groupes import COMMANDES, COMMERCIAL, COMPTABLE
from apps.comptes.tests.outils import entreprise
from apps.expeditions import livraisons
from apps.expeditions import services as shipments
from apps.expeditions.tests.conftest import (  # noqa: F401  (fixtures et outils)
    bought_mission,
    logistics,
    make_product,
    other_supplier,
    pack,
    paid_order,
    photo,
    pricing_params,
    product,
    ship_and_clear,
    supplier,
    team,
    tomorrow,
)
from apps.notifications import gateways
from apps.paiements import services as payments
from apps.paiements.models import LedgerEntry, Payment

OS = Order.Status


def collected(order):
    """Paiement unique réussi, comme après la notification de l'agrégateur : argent détenu, facture."""
    payment = Payment.objects.create(
        order=order,
        kind=Payment.Kind.ORDER,
        amount_xof=order.total_xof,
        confirmed_amount_xof=order.total_xof,
        provider="simulated",
        status=Payment.Status.SUCCEEDED,
        paid_at=timezone.now(),
    )
    payments._write(order, LedgerEntry.Kind.COLLECTION, order.total_xof, step="order", payment=payment)
    factures.issue(order)
    return order


@pytest.fixture
def sent(monkeypatch):
    outbox = []

    def send(self, phone, message):
        outbox.append((phone, message))
        return gateways.SendResult()

    monkeypatch.setattr(gateways.ConsoleGateway, "send", send)
    return outbox


def deliver(order, by, sent, capture):
    with capture(execute=True):
        delivery = livraisons.create_delivery(order, by)
    code = re.search(r"\b\d{6}\b", sent[-1][1]).group()
    livraisons.confirm(delivery, code, by)
    order.refresh_from_db()
    return delivery


@pytest.fixture
def delivered(team, supplier, product, tomorrow, logistics, sent, django_capture_on_commit_callbacks):
    """3 pièces à 3 000 FCFA (9 000 FCFA pour la ligne) + 1 000 FCFA de livraison, payée et remise."""
    order = paid_order(product, 3)
    Order.objects.filter(pk=order.pk).update(delivery_fee_xof=1_000, total_xof=10_000)
    order = collected(Order.objects.get(pk=order.pk))
    parcel = pack(supplier, bought_mission(team, supplier, tomorrow).lines.get(), 3)
    shipments.receive_shipment(ship_and_clear(team, [parcel]), team, received_parcels=[parcel.pk])
    deliver(order, logistics, sent, django_capture_on_commit_callbacks)
    assert order.status == OS.DELIVERED
    return order


@pytest.fixture
def item(delivered):
    return delivered.items.get()


@pytest.fixture
def accountant(db):
    return entreprise("+22670800001", COMPTABLE, email="compta@agence.test")


@pytest.fixture
def checker(db):
    """Responsable commercial : valide les remboursements, n'en demande pas (matrice « V »)."""
    return entreprise("+22670800002", COMMERCIAL, email="commercial@agence.test")


@pytest.fixture
def clerk(db):
    """Fonction Commandes : demande (matrice « Demande ») et traite les réclamations."""
    return entreprise("+22670800003", COMMANDES, email="commandes2@agence.test")


def pictures(n=1):
    return [
        SimpleUploadedFile(f"photo{i}.jpg", b"\xff\xd8\xff photo", content_type="image/jpeg")
        for i in range(n)
    ]
