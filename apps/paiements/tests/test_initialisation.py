"""Initialisation d'un paiement : montant serveur, commande figée, idempotence, tentatives."""

import threading
from datetime import timedelta

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.utils import timezone

from apps.commandes.models import Order, OrderItem, OrderLocked
from apps.commandes.tests.test_storefront import product  # noqa: F401  (fixture)
from apps.paiements import providers, services
from apps.paiements.models import Payment

from .test_paiements import (  # noqa: F401  (fixtures)
    _clean_cache,
    _pending,
    _start,
    cinetpay,
    logged,
    order,
    shopper,
)

PS = Payment.Status


def test_amount_sent_by_the_browser_is_ignored(logged, order):  # noqa: F811
    _start(logged, order, amount="5", montant="5", amount_xof="5", total="5")
    assert _pending(order).amount_xof == services.round_up_5(order.deposit_xof) == 12_005


def test_same_form_sent_twice_starts_one_payment(logged, order):  # noqa: F811
    first = _start(logged, order, key="cle-unique")
    second = _start(logged, order, key="cle-unique")
    assert order.payments.count() == 1
    assert first["Location"] == second["Location"]


def test_form_without_key_starts_nothing(logged, order):  # noqa: F811
    response = logged.post(f"/paiement/commande/{order.number}/", {"operator": "orange"})
    assert response["Location"] == f"/compte/commandes/{order.number}/"
    assert not order.payments.exists()


def test_attempts_per_hour_are_limited(logged, order, settings):  # noqa: F811
    settings.PAYMENT_MAX_ATTEMPTS_PER_HOUR = 3
    for _ in range(3):
        Payment.objects.create(
            order=order, kind="deposit", amount_xof=12_005, provider="simulated", status=PS.FAILED
        )
    with pytest.raises(services.PaymentError, match="Trop de tentatives"):
        services.start_payment(order, operator="orange", by=order.client, urls_for=lambda p: {})
    Payment.objects.update(created_at=timezone.now() - timedelta(hours=2))  # une heure plus tard
    payment, _ = services.start_payment(
        order, operator="orange", by=order.client, urls_for=lambda p: {"notify": "", "return": ""}
    )
    assert payment.status == PS.PENDING


@pytest.mark.django_db(transaction=True)
def test_simultaneous_starts_create_a_single_attempt(order):  # noqa: F811
    barrier = threading.Barrier(5)
    results, errors = [], []

    def run():
        try:
            barrier.wait()
            results.append(
                services.start_payment(
                    order, operator="orange", by=order.client, urls_for=lambda p: {"notify": "", "return": ""}
                )
            )
        except Exception as exc:  # erreur attendue pour les tentatives refusées
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=run) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert order.payments.count() == 1
    assert all(isinstance(e, services.PaymentError) for e in errors)
    assert {payment.pk for payment, _ in results} == {order.payments.get().pk}


def test_payment_addresses_never_come_from_the_host_header(logged, order, cinetpay, settings):  # noqa: F811
    settings.ALLOWED_HOSTS = ["*"]
    calls, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/p/x"},
    }
    _start(logged, order, HTTP_HOST="pirate.example")
    logged.post(
        f"/paiement/commande/{order.number}/",
        {"operator": "orange", "cle": "k2"},
        HTTP_HOST="pirate.example",
    )
    payload = calls[0][1]
    assert payload["notify_url"].startswith("https://importfaso.test/")
    assert payload["return_url"].startswith("https://importfaso.test/")


def test_site_url_is_required(settings, order):  # noqa: F811
    from apps.paiements.views import _absolute

    settings.SITE_URL = ""
    with pytest.raises(ImproperlyConfigured):
        _absolute("/paiement/notification/cinetpay/")


def test_cinetpay_refuses_plain_http_addresses(logged, order, cinetpay, settings):  # noqa: F811
    settings.SITE_URL = "http://importfaso.test"
    calls, _ = cinetpay
    _start(logged, order)
    assert calls == [] and order.payments.get().status == PS.FAILED


def test_order_is_frozen_once_a_payment_exists(logged, order, product):  # noqa: F811
    item = OrderItem.objects.create(
        order=order, product=product, product_name="x", unit_price_xof=100, quantity=1
    )
    _start(logged, order)
    order.refresh_from_db()
    order.total_xof = 1
    with pytest.raises(OrderLocked):
        order.save()
    item.quantity = 50
    with pytest.raises(OrderLocked):
        item.save()
    with pytest.raises(OrderLocked):
        item.delete()
    order.refresh_from_db()
    order.note = "Appeler avant"
    order.save()  # le reste de la commande peut encore changer


def test_new_order_keeps_a_copy_of_the_pricing_settings(client, product):  # noqa: F811
    from apps.backoffice.models import ExchangeRate
    from apps.comptes.models import User

    user = User.objects.create_user(phone="+22670900077")
    client.force_login(user)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": product.min_order_qty})
    client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "A", "contact_phone": "70 00 00 11"}
    )
    snapshot = Order.objects.get(client=user).pricing_snapshot
    rate = ExchangeRate.current()
    assert snapshot["exchange_rate"] == {"id": rate.pk, "cny_to_xof": str(rate.cny_to_xof)}
    assert snapshot["pricing_settings"]["deposit_rate"]


def test_resumed_attempt_keeps_its_page(logged, order):  # noqa: F811
    _start(logged, order)
    payment = _pending(order)
    assert payment.checkout_url == f"/paiement/simulation/{payment.reference}/"
    providers.SimulatedProvider.set_outcome(payment, providers.REFUSED)
    services.confirm_payment(payment.reference, source="test")
    _start(logged, order)  # tentative échouée : une nouvelle référence est créée
    assert order.payments.filter(status=PS.PENDING).get().reference != payment.reference
