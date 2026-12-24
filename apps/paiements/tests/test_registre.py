"""Registre comptable immuable, contraintes en base, transitions de statut d'un paiement."""

import pytest
from django.db import IntegrityError, connection, transaction

from apps.commandes.models import Order
from apps.paiements import providers, services
from apps.paiements.models import Credit, ImmutableError, LedgerEntry, Payment

from .test_paiements import _clean_cache, _notify, _pending, _start, logged, order, shopper  # noqa: F401

OS = Order.Status
PS = Payment.Status
L = LedgerEntry.Kind


def _pay(client, order):  # noqa: F811
    _start(client, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(client, payment)
    payment.refresh_from_db()
    order.refresh_from_db()
    return payment


def test_deposit_then_balance_write_the_ledger(logged, order):  # noqa: F811
    deposit = _pay(logged, order)
    assert services.due_amount(order, Payment.Kind.DEPOSIT) == 0
    assert list(order.ledger.values_list("kind", "step", "amount_xof")) == [
        (L.COLLECTION, "deposit", deposit.amount_xof)
    ]
    Order.objects.filter(pk=order.pk).update(status=OS.ARRIVED)
    order.refresh_from_db()
    assert services.due_amount(order, Payment.Kind.BALANCE) == order.balance_xof
    balance = _pay(logged, order)
    assert order.status == OS.BALANCE_PAID
    assert services.held(order) == deposit.amount_xof + balance.amount_xof
    assert balance.confirmed_amount_xof == balance.amount_xof and balance.check_count == 1


def test_ledger_and_credit_lines_cannot_change(logged, order):  # noqa: F811
    _pay(logged, order)
    entry = order.ledger.get()
    entry.amount_xof = 1
    with pytest.raises(ImmutableError):
        entry.save()
    with pytest.raises(ImmutableError):
        entry.delete()
    with pytest.raises(ImmutableError):
        LedgerEntry.objects.filter(pk=entry.pk).update(amount_xof=1)
    with pytest.raises(ImmutableError):
        Credit.objects.all().delete()


def test_database_refuses_to_change_a_ledger_line_even_without_django(logged, order):  # noqa: F811
    _pay(logged, order)
    entry = order.ledger.get()
    for sql in (
        "UPDATE payments_ledgerentry SET amount_xof = 1 WHERE id = %s",
        "DELETE FROM payments_ledgerentry WHERE id = %s",
    ):
        with pytest.raises(Exception, match="immuable"), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(sql, [entry.pk])
    assert LedgerEntry.objects.get(pk=entry.pk).amount_xof == entry.amount_xof


def _payment(order, **fields):  # noqa: F811
    return Payment.objects.create(
        order=order, kind="deposit", amount_xof=1000, provider="simulated", **fields
    )


def test_database_allows_one_running_attempt_per_step(order):  # noqa: F811
    _payment(order, status=PS.PENDING)
    with pytest.raises(IntegrityError), transaction.atomic():
        _payment(order, status=PS.INITIATED)


def test_database_allows_one_successful_payment_per_step(order):  # noqa: F811
    _payment(order, status=PS.SUCCEEDED)
    _payment(order, status=PS.SUCCEEDED, credited=True)  # argent rendu en avoir : autorisé
    with pytest.raises(IntegrityError), transaction.atomic():
        _payment(order, status=PS.SUCCEEDED)


def test_database_refuses_a_zero_amount(order):  # noqa: F811
    with pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.create(order=order, kind="deposit", amount_xof=0, provider="simulated")


@pytest.mark.parametrize("final", [PS.FAILED, PS.MISMATCH, PS.REFUNDED])
def test_final_status_never_changes(order, final):  # noqa: F811
    payment = _payment(order, status=final)
    with pytest.raises(services.PaymentError):
        services.set_status(payment, PS.SUCCEEDED)


def test_reference_is_new_and_unguessable_for_each_attempt(order):  # noqa: F811
    first = _payment(order, status=PS.FAILED)
    second = _payment(order, status=PS.FAILED)
    assert first.reference != second.reference
    assert first.reference.startswith("IFP") and len(first.reference) == 19
