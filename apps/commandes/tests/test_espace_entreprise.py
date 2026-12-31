"""Commandes et alertes de paiement dans l'espace entreprise : l'équipe n'a plus l'administration."""

import pytest
from django.urls import reverse

from apps.commandes import factures
from apps.commandes.models import Order
from apps.comptes.groupes import CATALOGUE, COMMANDES, COMPTABLE
from apps.comptes.tests.outils import client_verifie, entreprise, login_team
from apps.paiements.models import PaymentAlert

pytestmark = pytest.mark.django_db
S = Order.Status


@pytest.fixture
def order(db):
    return _order(S.PENDING_PAYMENT, "+22670555001")


def _order(status, phone):
    return Order.objects.create(
        client=client_verifie(phone, first_name="Awa"),
        status=status,
        contact_name="Awa O.",
        contact_phone="70555001",
        subtotal_xof=9000,
        total_xof=9000,
    )


def _page(client, order):
    return client.get(reverse("company:order", args=[order.number]))


def test_the_team_finds_and_opens_an_order(client, order):
    login_team(client, entreprise("+22670555002", COMMANDES))
    other = _order(S.PROCESSING, "+22670555003")
    url = reverse("company:orders")
    assert order.number in client.get(url).content.decode()
    html = client.get(url, {"statut": "processing,paid"}).content.decode()
    assert other.number in html and order.number not in html
    assert order.number in client.get(url, {"q": order.number}).content.decode()
    html = _page(client, order).content.decode()
    assert "Awa O." in html and "<h2>Paiements</h2>" not in html  # sans le droit de voir les paiements


def test_access_follows_the_function(client, order):
    login_team(client, entreprise("+22670555004", CATALOGUE))
    assert _page(client, order).status_code == 403
    assert client.get(reverse("company:orders")).status_code == 403
    client.force_login(order.client)
    assert _page(client, order).status_code == 404


def test_only_manual_statuses_are_accepted(client, order):
    login_team(client, entreprise("+22670555005", COMMANDES))
    url = reverse("company:order_action", args=[order.number])
    client.post(url, {"action": "statut", "statut": "paid"})  # suit un paiement, jamais une personne
    order.refresh_from_db()
    assert order.status == S.PENDING_PAYMENT
    client.post(url, {"action": "statut", "statut": "cancelled"})
    order.refresh_from_db()
    assert order.status == S.CANCELLED


def test_reading_is_not_changing(client, order):
    login_team(client, entreprise("+22670555006", COMPTABLE))
    assert "<h2>Paiements</h2>" in _page(client, order).content.decode()
    url = reverse("company:order_action", args=[order.number])
    assert client.post(url, {"action": "statut", "statut": "cancelled"}).status_code == 403
    order.refresh_from_db()
    assert order.status == S.PENDING_PAYMENT


def test_refund_needs_a_reason_and_the_right(client):
    order = _order(S.PAID, "+22670555007")
    url = reverse("company:order_action", args=[order.number])
    login_team(client, entreprise("+22670555008", COMMANDES))
    assert "Annuler et rembourser" in _page(client, order).content.decode()
    client.post(url, {"action": "rembourser", "mode": "credit", "reason": ""})
    order.refresh_from_db()
    assert order.status == S.PAID
    client.post(url, {"action": "rembourser", "mode": "credit", "reason": "Client a changé d'avis"})
    order.refresh_from_db()
    assert order.status in (S.REFUNDING, S.REFUNDED)


def test_invoice_opens_from_the_order(client):
    order = _order(S.PAID, "+22670555009")
    invoice = factures.issue(order)
    login_team(client, entreprise("+22670555010", COMMANDES))
    url = reverse("company:invoice_pdf", args=[invoice.number])
    assert url in _page(client, order).content.decode()
    assert client.get(url).content.startswith(b"%PDF")


def test_payment_alert_is_settled_in_the_company_space(client):
    alert = PaymentAlert.objects.create(kind=PaymentAlert.Kind.PROVIDER_DOWN, message="Agrégateur muet")
    url = reverse("company:alert_resolve", args=[alert.pk])
    login_team(client, entreprise("+22670555011", COMMANDES))
    assert "Agrégateur muet" not in client.get(reverse("company:orders")).content.decode()
    assert client.post(url).status_code == 403
    accountant = entreprise("+22670555012", COMPTABLE)
    login_team(client, accountant)
    assert "Agrégateur muet" in client.get(reverse("company:orders")).content.decode()
    client.post(url)
    alert.refresh_from_db()
    assert alert.resolved_at and alert.resolved_by == accountant
