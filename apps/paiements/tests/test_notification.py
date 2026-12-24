"""Notification de l'agrégateur (webhook) : chaque attaque ou incident du cahier a son test."""

import threading

import pytest
from django.db import connection
from django.test import Client

from apps.commandes.models import Order
from apps.paiements import providers
from apps.paiements.models import Credit, LedgerEntry, Payment, PaymentAlert

from .test_paiements import (  # noqa: F401  (fixtures)
    _accepted,
    _clean_cache,
    _pending,
    _start,
    cinetpay,
    logged,
    order,
    shopper,
)

OS = Order.Status
PS = Payment.Status
URL = "/paiement/notification/cinetpay/"


@pytest.fixture
def pending(logged, order, cinetpay):  # noqa: F811
    _, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/x"},
    }
    _start(logged, order)
    return _pending(order)


def _data(payment, **changes):
    return {
        "cpm_site_id": "123456",
        "cpm_trans_id": payment.reference,
        "cpm_amount": str(payment.amount_xof),
        "cpm_currency": "XOF",
        **changes,
    }


def _signed(data):
    return providers.CinetPayProvider().expected_token(data)


def _post(client, data, token, **extra):
    return client.post(URL, data, headers={"x-token": token}, **extra)


def _state(payment, order):  # noqa: F811
    payment.refresh_from_db()
    order.refresh_from_db()
    return payment.status, order.status


def _answer(cinetpay, **data):  # noqa: F811
    _, answers = cinetpay
    answers["/payment/check"] = lambda p: {"code": "00", "message": "x", "data": data}


def test_missing_signature_is_rejected(client, pending, order):  # noqa: F811
    assert client.post(URL, _data(pending)).status_code == 400
    assert _state(pending, order) == (PS.PENDING, OS.PENDING_DEPOSIT)


def test_body_changed_after_signing_is_rejected(client, pending, order):  # noqa: F811
    token = _signed(_data(pending))
    assert _post(client, _data(pending, cpm_amount="5"), token).status_code == 400
    assert _state(pending, order) == (PS.PENDING, OS.PENDING_DEPOSIT)


def test_notification_for_another_site_is_rejected(client, pending, order):  # noqa: F811
    data = _data(pending, cpm_site_id="999")
    assert _post(client, data, _signed(data)).status_code == 400


def test_unknown_transaction_is_rejected(client, pending):  # noqa: F811
    data = _data(pending, cpm_trans_id="IFP0000000000000000")
    assert _post(client, data, _signed(data)).status_code == 400


def test_every_rejection_looks_the_same(client, pending):  # noqa: F811
    unknown = _data(pending, cpm_trans_id="IFPNOPE")
    responses = [
        client.post(URL, _data(pending)),
        _post(client, _data(pending), "faux"),
        _post(client, unknown, _signed(unknown)),
        client.post("/paiement/notification/inconnu/", {}),
    ]
    assert {(r.status_code, r.content) for r in responses} == {(400, "Refusé".encode())}


@pytest.mark.parametrize(
    ("amount", "currency"),
    [(100, "XOF"), (1_000_000, "XOF"), (None, "XOF"), ("same", "EUR")],
    ids=["montant-inferieur", "montant-superieur", "montant-absent", "autre-devise"],
)
def test_wrong_amount_or_currency_is_never_validated(client, pending, order, cinetpay, amount, currency):  # noqa: F811
    amount = pending.amount_xof if amount == "same" else amount
    _answer(cinetpay, status="ACCEPTED", amount=amount, currency=currency, payment_method="OMBF")
    data = _data(pending)
    assert _post(client, data, _signed(data)).status_code == 200
    assert _state(pending, order) == (PS.MISMATCH, OS.PENDING_DEPOSIT)
    assert not LedgerEntry.objects.filter(order=order).exists()
    assert PaymentAlert.objects.filter(kind="mismatch", payment=pending).exists()


def test_refusal_by_the_aggregator_fails_the_payment(client, pending, order, cinetpay):  # noqa: F811
    _answer(cinetpay, status="REFUSED")
    data = _data(pending)
    _post(client, data, _signed(data))
    assert _state(pending, order) == (PS.FAILED, OS.PENDING_DEPOSIT)


def test_verification_api_down_leaves_the_payment_pending(client, pending, order, cinetpay):  # noqa: F811
    _, answers = cinetpay

    def down(payload):
        raise providers.ProviderError("injoignable")

    answers["/payment/check"] = down
    data = _data(pending)
    assert _post(client, data, _signed(data)).status_code == 503
    assert _state(pending, order) == (PS.PENDING, OS.PENDING_DEPOSIT)
    assert PaymentAlert.objects.filter(kind="provider_down").exists()


def test_replayed_notification_credits_once(client, pending, order, cinetpay):  # noqa: F811
    _answer(cinetpay, **_accepted(pending.amount_xof)(None)["data"])
    data = _data(pending)
    for _ in range(2):
        assert _post(client, data, _signed(data)).status_code == 200
    assert _state(pending, order) == (PS.SUCCEEDED, OS.DEPOSIT_PAID)
    assert LedgerEntry.total(order) == pending.amount_xof and Credit.balance(order.client) == 0


@pytest.mark.django_db(transaction=True)
def test_ten_parallel_replays_credit_once(pending, order, cinetpay):  # noqa: F811
    _answer(cinetpay, **_accepted(pending.amount_xof)(None)["data"])
    data = _data(pending)
    token = _signed(data)
    barrier = threading.Barrier(10)
    codes = []

    def replay(n):
        try:
            barrier.wait()
            codes.append(_post(Client(), data, token, REMOTE_ADDR=f"10.0.0.{n}").status_code)
        finally:
            connection.close()

    threads = [threading.Thread(target=replay, args=(n,)) for n in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert codes == [200] * 10
    assert _state(pending, order) == (PS.SUCCEEDED, OS.DEPOSIT_PAID)
    assert LedgerEntry.objects.filter(order=order, kind="collection").count() == 1
    assert order.status_logs.filter(to_status=OS.DEPOSIT_PAID).count() == 1
    assert Credit.balance(order.client) == 0


def test_oversized_body_is_rejected(client, pending):  # noqa: F811
    data = _data(pending, cpm_designation="x" * 20_000)
    assert _post(client, data, _signed(data)).status_code == 400


def test_ip_allowlist(client, pending, settings, cinetpay):  # noqa: F811
    _answer(cinetpay, status="PENDING")
    settings.PAYMENT_NOTIFY_IPS = ["41.207.0.0/16"]
    data = _data(pending)
    assert _post(client, data, _signed(data), REMOTE_ADDR="203.0.113.9").status_code == 400
    assert _post(client, data, _signed(data), REMOTE_ADDR="41.207.12.3").status_code == 200


def test_notifications_are_rate_limited_per_ip(client, pending, settings):  # noqa: F811
    settings.PAYMENT_NOTIFY_RATE_PER_MINUTE = 3
    codes = [client.post(URL, {}).status_code for _ in range(4)]
    assert codes == [400, 400, 400, 429]


def test_burst_of_bad_signatures_raises_one_alert(client, pending, settings):  # noqa: F811
    settings.PAYMENT_BAD_SIGNATURE_ALERT = 3
    for _ in range(6):
        _post(client, _data(pending), "faux")
    assert PaymentAlert.objects.filter(kind="bad_signature").count() == 1


def test_saved_responses_hide_keys_and_phone_numbers():
    clean = providers.sanitize(
        {
            "apikey": "k",
            "data": {"cel_phone_num": "70123456", "customer_phone_number": "+22670123456", "x": 1},
        }
    )
    assert clean == {
        "apikey": "•••",
        "data": {"cel_phone_num": "•• 56", "customer_phone_number": "•• 56", "x": 1},
    }
