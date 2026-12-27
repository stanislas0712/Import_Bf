"""Lot 4 : panier, commandes, paiement unique (cahier v2, § 7 ; RG-PRX-07).

Critère d'acceptation : un webhook rejoué 10 fois ne crédite qu'une fois (RG-PAY-02) ; un
montant, une devise ou une signature incorrects sont refusés (RG-PAY-01, RG-PAY-02). Les cas
d'attaque détaillés sont dans test_notification.py ; ce fichier reprend le critère du lot et
couvre l'expiration des commandes (RG-PAY-04) et les zones de livraison (RG-PRX-07).
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.backoffice.models import DeliveryZone, PricingSettings
from apps.commandes import services as orders
from apps.commandes.models import Invoice, Order
from apps.comptes.groupes import COMMANDES, COMMERCIAL
from apps.comptes.tests.outils import entreprise, login_team
from apps.journal.models import AuditLog
from apps.paiements import providers, services
from apps.paiements.models import Credit, LedgerEntry, Payment

from .test_notification import _answer, _data, _post, _signed, _state, pending  # noqa: F401
from .test_paiements import (  # noqa: F401  (fixtures)
    _accepted,
    _clean_cache,
    _notify,
    _start,
    cinetpay,
    logged,
    order,
    shopper,
)

OS = Order.Status
PS = Payment.Status


# --- Critère d'acceptation (RG-PAY-01, RG-PAY-02) ---------------------------------------------


def test_webhook_replayed_ten_times_credits_once(client, pending, order, cinetpay):  # noqa: F811
    """RG-PAY-02 : dix fois la même notification signée → un seul encaissement, une facture."""
    _answer(cinetpay, **_accepted(pending.amount_xof)(None)["data"])
    data = _data(pending)
    for _ in range(10):
        assert _post(client, data, _signed(data)).status_code == 200
    assert _state(pending, order) == (PS.SUCCEEDED, OS.PAID)
    assert LedgerEntry.objects.filter(order=order, kind="collection").count() == 1
    assert LedgerEntry.total(order) == pending.amount_xof
    assert Invoice.objects.filter(order=order).count() == 1
    assert order.status_logs.filter(to_status=OS.PAID).count() == 1
    assert Credit.balance(order.client) == 0


@pytest.mark.parametrize(
    "change",
    ["montant", "devise", "signature"],
)
def test_wrong_amount_currency_or_signature_is_refused(client, pending, order, cinetpay, change):  # noqa: F811
    """RG-PAY-01 / RG-PAY-02 : la commande reste à payer, aucun encaissement."""
    amount = pending.amount_xof - 5 if change == "montant" else pending.amount_xof
    currency = "EUR" if change == "devise" else "XOF"
    _answer(cinetpay, status="ACCEPTED", amount=amount, currency=currency, payment_method="OMBF")
    data = _data(pending)
    token = "faux" if change == "signature" else _signed(data)
    status_code = _post(client, data, token).status_code
    assert status_code == (400 if change == "signature" else 200)
    order.refresh_from_db()
    assert order.status == OS.PENDING_PAYMENT
    assert not LedgerEntry.objects.filter(order=order).exists()


# --- RG-PAY-04 : commande non payée expirée après 24 h ----------------------------------------


def _age(order, hours):  # noqa: F811
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(hours=hours))


def test_unpaid_order_expires_after_24_hours(order):  # noqa: F811
    _age(order, 23)
    assert services.expire_unpaid_orders() == 0
    _age(order, 24.01)
    assert services.expire_unpaid_orders() == 1
    order.refresh_from_db()
    assert order.status == OS.EXPIRED
    log = order.status_logs.get(to_status=OS.EXPIRED)
    assert log.from_status == OS.PENDING_PAYMENT and log.changed_by is None
    assert AuditLog.objects.filter(action="order_status", object_id=str(order.pk)).exists()
    assert services.expire_unpaid_orders() == 0  # une seule fois


def test_payment_delay_is_a_parameter(order, pricing_params):  # noqa: F811
    """Durées et seuils sont des paramètres : 48 h au lieu de 24."""
    current = PricingSettings.current()
    current.pk = None
    current.order_payment_hours = 48
    current.save()
    _age(order, 30)
    assert services.expire_unpaid_orders() == 0
    _age(order, 49)
    assert services.expire_unpaid_orders() == 1


def test_paid_order_never_expires(logged, order):  # noqa: F811
    _start(logged, order)
    payment = order.payments.get()
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(logged, payment)
    _age(order, 100)
    assert services.expire_unpaid_orders() == 0
    order.refresh_from_db()
    assert order.status == OS.PAID


def test_reserved_credit_is_given_back_on_expiry(logged, order, shopper):  # noqa: F811
    Credit.objects.create(client=shopper, amount_xof=2_000, reason="Remboursement")
    _start(logged, order)  # 2 000 réservés sur la commande
    assert Credit.balance(shopper) == 0
    _age(order, 25)
    services.expire_unpaid_orders()
    assert Credit.balance(shopper) == 2_000


def test_payment_received_after_expiry_becomes_a_credit(client, logged, order, shopper):  # noqa: F811
    """RG-PAY-04 : jamais une perte pour le client ; la commande reste expirée."""
    _start(logged, order)
    payment = order.payments.get()
    _age(order, 25)
    services.expire_unpaid_orders()
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    for _ in range(3):
        _notify(client, payment)
    order.refresh_from_db()
    payment.refresh_from_db()
    assert order.status == OS.EXPIRED
    assert payment.status == PS.SUCCEEDED and payment.credited
    assert Credit.balance(shopper) == payment.amount_xof  # crédité une seule fois


def test_expired_order_cannot_be_paid_nor_set_by_hand(logged, order):  # noqa: F811
    _age(order, 25)
    services.expire_unpaid_orders()
    _start(logged, order)
    assert not order.payments.exists()
    assert OS.EXPIRED in orders.AUTOMATIC_STATUSES
    with pytest.raises(orders.OrderError):
        orders.change_status(order, OS.PENDING_PAYMENT)


def test_expired_order_page_explains_what_to_do(logged, order):  # noqa: F811
    _age(order, 25)
    services.expire_unpaid_orders()
    page = logged.get(f"/compte/commandes/{order.number}/").content.decode()
    assert "Expirée" in page and "Repassez-la depuis le catalogue" in page
    assert 'class="timeline"' not in page  # pas de frise : la commande ne progressera plus


# --- RG-PRX-07 : livraison selon la zone ------------------------------------------------------


@pytest.fixture
def pricing_params(db):
    from decimal import Decimal

    return PricingSettings.objects.create(
        supplier_commission=Decimal("0.05"),
        transfer_fee=Decimal("0.03"),
        customs_rate=Decimal("0.2"),
        margin_rate=Decimal("0.25"),
    )


def test_existing_flat_fee_became_the_ouagadougou_zone(db):
    """Migration de données : le montant unique d'avant (1 500 FCFA) est conservé."""
    import importlib

    from django.apps import apps

    DeliveryZone.objects.all().delete()
    migration = importlib.import_module("apps.backoffice.migrations.0009_zones_de_livraison")
    migration.zone_existante(apps, None)
    migration.zone_existante(apps, None)  # rejouable sans doublon
    zone = DeliveryZone.objects.get(name="Ouagadougou")
    assert zone.fee_xof == 1_500 and zone.is_active


def test_home_delivery_needs_an_active_zone(db):
    with pytest.raises(orders.OrderError, match="zone"):
        orders.delivery_fee("home")
    zone = DeliveryZone.objects.create(name="Bobo-Dioulasso", fee_xof=3_000, is_active=False)
    with pytest.raises(orders.OrderError, match="zone"):
        orders.delivery_fee("home", zone)
    assert orders.delivery_fee("pickup") == 0


def test_zone_management_is_refused_without_rights(client, db):
    assert client.get("/entreprise/prix/").status_code == 302
    login_team(client, entreprise("+22670000901", COMMANDES))
    response = client.post(
        "/entreprise/prix/",
        {"kind": "zone", "zone-name": "Koudougou", "zone-fee_xof": "2000", "zone-position": "1"},
    )
    assert response.status_code == 403
    assert not DeliveryZone.objects.filter(name="Koudougou").exists()


def test_zone_fee_change_keeps_existing_orders(client, shopper):  # noqa: F811
    """Les frais sont copiés dans la commande : changer la zone ne modifie aucun montant figé."""
    zone, _ = DeliveryZone.objects.get_or_create(name="Ouagadougou", defaults={"fee_xof": 1_500})
    placed = Order.objects.create(
        client=shopper,
        contact_name="Awa",
        contact_phone=shopper.phone,
        delivery_method="home",
        delivery_zone=zone,
        delivery_zone_name=zone.name,
        subtotal_xof=10_000,
        delivery_fee_xof=1_500,
        total_xof=11_500,
    )
    login_team(client, entreprise("+22670000902", COMMERCIAL))
    client.post(
        "/entreprise/prix/",
        {
            "kind": "zone",
            "zone_id": zone.pk,
            "zone-name": zone.name,
            "zone-fee_xof": "2000",
            "zone-position": "0",
            "zone-is_active": "on",
        },
    )
    zone.refresh_from_db()
    placed.refresh_from_db()
    assert zone.fee_xof == 2_000
    assert (placed.delivery_fee_xof, placed.total_xof) == (1_500, 11_500)
    assert AuditLog.objects.filter(action="pricing_setting", object_id=str(zone.pk)).exists()
