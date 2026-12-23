"""Remise au client : code envoyé après le solde, essais limités, droits, aucun contournement."""

import re
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.utils import timezone

from apps.commandes import remise, services
from apps.commandes.models import HandoverCode, Order
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from apps.journal.models import AuditLog
from apps.notifications import gateways
from apps.notifications.models import SmsLog

S = Order.Status


@pytest.fixture
def sent(monkeypatch):
    outbox = []

    def send(self, phone, message):
        outbox.append((phone, message))
        return gateways.SendResult()

    monkeypatch.setattr(gateways.ConsoleGateway, "send", send)
    return outbox


@pytest.fixture
def order(db):
    client = User.objects.create_user(phone="+22670960001", sms_notifications=False)
    return Order.objects.create(
        client=client,
        status=S.ARRIVED,
        contact_name="Awa",
        contact_phone="+22670960099",
        subtotal_xof=20_000,
        total_xof=20_000,
        deposit_xof=10_000,
    )


@pytest.fixture
def code(order, sent, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        services.change_status(order, S.BALANCE_PAID)
    return re.search(r"\b\d{6}\b", sent[-1][1]).group()


def _wrong(code):
    return "111111" if code != "111111" else "222222"


def _url(order, suffix=""):
    return f"/admin/orders/order/{order.pk}/remise/{suffix}"


@pytest.fixture
def boss(client, db):
    return login_team(client, User.objects.create_superuser(phone="+22670960009", password="pw-solide-123"))


def test_code_is_sent_once_the_balance_is_paid_and_never_stored(order, code, sent):
    assert len(sent) == 1 and sent[0][0] == order.client.phone  # même avec les SMS de suivi coupés
    assert "solde reçu" in sent[0][1]
    assert len(sent[0][1]) <= 160
    log = SmsLog.objects.get()
    assert log.kind == "handover" and code not in log.content
    assert code not in HandoverCode.objects.get().code_hash


def test_right_code_delivers_only_once(order, code):
    remise.confirm(order, f" {code[:3]} {code[3:]} ")
    order.refresh_from_db()
    assert order.status == S.DELIVERED
    with pytest.raises(remise.HandoverError, match="déjà remise"):
        remise.confirm(order, code)


def test_no_delivery_without_the_code(order, code):
    with pytest.raises(services.OrderError, match="code de remise"):
        services.change_status(order, S.DELIVERED)


def test_no_code_before_the_balance_is_paid(order):
    with pytest.raises(remise.HandoverError):
        remise.send_code(order)
    with pytest.raises(remise.HandoverError, match="solde"):
        remise.confirm(order, "123456")


def test_code_is_blocked_after_too_many_attempts(order, code):
    for _ in range(remise.MAX_ATTEMPTS):
        with pytest.raises(remise.HandoverError, match="incorrect"):
            remise.confirm(order, _wrong(code))
    with pytest.raises(remise.HandoverError, match="bloqué"):
        remise.confirm(order, code)
    order.refresh_from_db()
    assert order.status == S.BALANCE_PAID
    assert AuditLog.objects.filter(action="handover", note__contains="bloqué").count() == 1


def test_expired_code_is_refused(order, code):
    HandoverCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(remise.HandoverError, match="expiré"):
        remise.confirm(order, code)


def test_new_code_replaces_the_old_one(boss, order, code, sent, django_capture_on_commit_callbacks):
    HandoverCode.objects.update(attempts=remise.MAX_ATTEMPTS)
    with django_capture_on_commit_callbacks(execute=True):
        boss.post(_url(order, "renvoyer/"))
    new = re.search(r"\b\d{6}\b", sent[-1][1]).group()
    assert len(sent) == 2
    if new != code:
        with pytest.raises(remise.HandoverError, match="incorrect"):
            remise.confirm(order, code)
    remise.confirm(order, new)
    assert AuditLog.objects.filter(action="handover", note__contains="Nouveau code").exists()


def test_agency_screen(boss, order, code):
    assert "Remettre au client (code)" in boss.get(f"/admin/orders/order/{order.pk}/change/").content.decode()
    page = boss.get(_url(order)).content.decode()
    assert "Code de remise" in page and code not in page and order.client.phone not in page
    # L'essai raté reste compté alors que la page répond normalement.
    assert "Il reste 4 essais" in boss.post(_url(order), {"code": _wrong(code)}).content.decode()
    assert HandoverCode.objects.get().attempts == 1
    assert boss.post(_url(order), {"code": code}).status_code == 302
    order.refresh_from_db()
    assert order.status == S.DELIVERED
    assert boss.get(_url(order)).status_code == 302


def test_action_opens_the_screen_and_direct_delivery_is_gone(boss, order, code):
    data = {"action": "hand_over", "_selected_action": [order.pk]}
    assert boss.post("/admin/orders/order/", data).url == _url(order)
    boss.post("/admin/orders/order/", {**data, "action": "to_delivered"})
    order.refresh_from_db()
    assert order.status == S.BALANCE_PAID


def test_permission_is_required(client, order, code):
    agent = User.objects.create_user(phone="+22670960010", role=User.Role.LOGISTICS, is_staff=True)
    agent.user_permissions.add(*Permission.objects.filter(codename__in=["view_order", "change_order"]))
    login_team(client, agent)
    assert client.get(_url(order)).status_code == 403
    assert client.post(_url(order, "renvoyer/")).status_code == 403
    agent.user_permissions.add(Permission.objects.get(codename="peut_remettre"))
    assert client.get(_url(order)).status_code == 200


def test_client_page_explains_the_code_without_showing_it(client, order, code):
    client.force_login(order.client)
    html = client.get(f"/compte/commandes/{order.number}/").content.decode()
    assert "code de remise" in html and code not in html
