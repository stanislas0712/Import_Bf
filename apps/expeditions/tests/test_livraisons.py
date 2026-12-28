"""Remise au client par livraison (RG-LIV-01) : code à 6 chiffres par SMS, 5 essais au plus.

Ces tests reprennent ceux de l'ancien apps/commandes/tests/test_remise.py : le code passe de
la commande à la livraison (lot 6, E3), pour qu'une commande puisse se remettre en plusieurs
fois. Chaque garantie est conservée : code jamais stocké en clair, une seule remise,
blocage après 5 essais, expiration, nouveau code, droits, aucun contournement par l'admin.
"""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.commandes import services as orders
from apps.commandes.models import Order
from apps.comptes.groupes import CATALOGUE, COMMANDES
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise, login_team
from apps.expeditions import livraisons
from apps.expeditions import services as shipments
from apps.expeditions.models import MAX_CODE_ATTEMPTS, Delivery
from apps.journal.models import AuditLog
from apps.notifications import gateways
from apps.notifications.models import SmsLog

from .conftest import bought_mission, pack, paid_order, ship_and_clear

OS = Order.Status


@pytest.fixture
def sent(monkeypatch):
    outbox = []

    def send(self, phone, message):
        outbox.append((phone, message))
        return gateways.SendResult()

    monkeypatch.setattr(gateways.ConsoleGateway, "send", send)
    return outbox


@pytest.fixture
def order(team, supplier, product, tomorrow):
    """Commande de 2 pièces, achetée, mise en colis, expédiée, dédouanée et reçue."""
    order = paid_order(product, 2)
    order.client.sms_notifications = False
    order.client.save(update_fields=["sms_notifications"])
    parcel = pack(supplier, bought_mission(team, supplier, tomorrow).lines.get(), 2)
    shipments.receive_shipment(ship_and_clear(team, [parcel]), team, received_parcels=[parcel.pk])
    order.refresh_from_db()
    assert order.status == OS.AWAITING_DELIVERY
    return order


@pytest.fixture
def delivery(order, team, sent, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        return livraisons.create_delivery(order, team)


@pytest.fixture
def code(delivery, sent):
    return re.search(r"\b\d{6}\b", sent[-1][1]).group()


def _wrong(code):
    return "111111" if code != "111111" else "222222"


@pytest.fixture
def boss(client, db):
    return login_team(client, User.objects.create_superuser(phone="+22670960009", password="pw-solide-123"))


def _page(order):
    return reverse("company:order_deliveries", args=[order.number])


def _action(delivery):
    return reverse("company:delivery_action", args=[delivery.pk])


def test_code_is_sent_with_the_delivery_and_never_stored(order, delivery, code, sent):
    sms = [message for phone, message in sent if phone == order.client.phone]
    assert len(sms) == 1  # même avec les SMS de suivi coupés
    assert "prête" in sms[0] and "Code de remise" in sms[0] and len(sms[0]) <= 160
    log = SmsLog.objects.get(kind="handover")
    assert code not in log.content
    delivery.refresh_from_db()
    assert code not in delivery.code_hash


def test_right_code_delivers_only_once(order, delivery, code, team):
    livraisons.confirm(delivery, f" {code[:3]} {code[3:]} ", team)
    order.refresh_from_db()
    assert order.status == OS.DELIVERED
    with pytest.raises(livraisons.DeliveryError, match="déjà remise"):
        livraisons.confirm(delivery, code, team)


def test_no_delivery_without_the_code(order, delivery):
    with pytest.raises(orders.OrderError, match="code de remise"):
        orders.change_status(order, OS.DELIVERED)


def test_nothing_to_deliver_before_reception(team, product):
    order = paid_order(product, 1)
    with pytest.raises(livraisons.DeliveryError, match="Rien à livrer"):
        livraisons.create_delivery(order, team)


def test_cannot_deliver_more_than_received(order, team, delivery):
    with pytest.raises(livraisons.DeliveryError, match="Aucune pièce"):
        livraisons.create_delivery(order, team)  # tout est déjà pris par la première livraison


def test_code_is_blocked_after_too_many_attempts(order, delivery, code, team):
    for _ in range(MAX_CODE_ATTEMPTS):
        with pytest.raises(livraisons.DeliveryError, match="incorrect"):
            livraisons.confirm(delivery, _wrong(code), team)
    with pytest.raises(livraisons.DeliveryError, match="bloqué"):
        livraisons.confirm(delivery, code, team)
    order.refresh_from_db()
    assert order.status == OS.AWAITING_DELIVERY
    assert AuditLog.objects.filter(action="handover", note__contains="bloqué").count() == 1


def test_expired_code_is_refused(delivery, code, team):
    Delivery.objects.update(code_expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(livraisons.DeliveryError, match="expiré"):
        livraisons.confirm(delivery, code, team)


def test_new_code_replaces_the_old_one(
    boss, order, delivery, code, sent, team, django_capture_on_commit_callbacks
):
    Delivery.objects.update(code_attempts=MAX_CODE_ATTEMPTS)
    with django_capture_on_commit_callbacks(execute=True):
        boss.post(_action(delivery), {"action": "code"})
    new = re.search(r"\b\d{6}\b", sent[-1][1]).group()
    if new != code:
        with pytest.raises(livraisons.DeliveryError, match="incorrect"):
            livraisons.confirm(delivery, code, team)
    livraisons.confirm(delivery, new, team)
    assert AuditLog.objects.filter(action="handover", note__contains="Nouveau code").exists()


def test_failed_delivery_is_replanned_and_keeps_its_code(order, delivery, code, team):
    livraisons.start(delivery, team)
    with pytest.raises(livraisons.DeliveryError, match="pourquoi"):
        livraisons.fail(delivery, team, " ")
    livraisons.fail(delivery, team, "Client absent")
    with pytest.raises(livraisons.DeliveryError, match="replanifier"):
        livraisons.confirm(delivery, code, team)
    livraisons.replan(delivery, team)
    livraisons.confirm(delivery, code, team)
    order.refresh_from_db()
    assert order.status == OS.DELIVERED


def test_agency_screen(boss, order, delivery, code):
    page = boss.get(_page(order)).content.decode()
    assert delivery.number in page and code not in page and order.client.phone not in page
    response = boss.post(_action(delivery), {"action": "remettre", "code": _wrong(code)}, follow=True)
    assert "Il reste 4 essais" in response.content.decode()
    delivery.refresh_from_db()
    assert delivery.code_attempts == 1  # l'essai raté reste compté
    boss.post(_action(delivery), {"action": "remettre", "code": code})
    order.refresh_from_db()
    assert order.status == OS.DELIVERED


def test_admin_cannot_deliver_directly(boss, order, delivery):
    page = boss.get(f"/admin/orders/order/{order.pk}/change/").content.decode()
    assert _page(order) in page
    boss.post("/admin/orders/order/", {"action": "to_delivered", "_selected_action": [order.pk]})
    order.refresh_from_db()
    assert order.status == OS.AWAITING_DELIVERY


def test_hand_over_needs_the_right(client, order, delivery, code, logistics):
    """Logistique remet ; Commandes voit les livraisons (L) sans remettre ; client et autres : refus."""
    login_team(client, entreprise("+22670960011", COMMANDES))
    assert client.get(_page(order)).status_code == 200
    assert client.post(_action(delivery), {"action": "remettre", "code": code}).status_code == 403
    assert client.post(_action(delivery), {"action": "code"}).status_code == 403
    assert client.post(reverse("company:delivery_create", args=[order.number])).status_code == 403
    login_team(client, entreprise("+22670960012", CATALOGUE))
    assert client.get(_page(order)).status_code == 403
    client.force_login(order.client)
    assert client.get(_page(order)).status_code == 404
    login_team(client, logistics)
    client.post(_action(delivery), {"action": "remettre", "code": code})
    order.refresh_from_db()
    assert order.status == OS.DELIVERED


def test_client_page_explains_the_code_without_showing_it(client, order, delivery, code):
    client.force_login(order.client)
    html = client.get(f"/compte/commandes/{order.number}/").content.decode()
    assert "code de remise" in html and code not in html and delivery.number in html
