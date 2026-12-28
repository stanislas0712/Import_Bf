"""Remboursements, avoirs et encaissements manuels : droits, plafond, double validation.

Lot 8 (RG-ACC-04, décision du 28/12/2026) : toute opération est validée par une seconde
personne, sans seuil. Les tests qui vérifiaient l'exécution immédiate sous le seuil vérifient
désormais l'attente de la validation, puis le même résultat après elle.
"""

import threading

import pytest
from django.contrib.auth.models import Permission
from django.db import connection

from apps.commandes.models import Order
from apps.comptes.models import User
from apps.journal.models import AuditLog
from apps.paiements import operations, providers, services
from apps.paiements.models import Credit, LedgerEntry, ManualOperation, Payment

from .test_paiements import _clean_cache, _notify, _pending, _start, logged, order, shopper  # noqa: F401

OS = Order.Status
PS = Payment.Status
OP = ManualOperation


def _agent(phone, allowed=True, validate=True):
    user = User.objects.create_user(phone=phone, role=User.Role.MANAGER, is_staff=True)
    if allowed:
        user.user_permissions.add(Permission.objects.get(codename="peut_rembourser"))
    if validate:
        user.user_permissions.add(Permission.objects.get(codename="peut_valider_remboursement"))
    return User.objects.get(pk=user.pk)


@pytest.fixture
def anna(db):
    return _agent("+22670911001")


@pytest.fixture
def bruno(db):
    return _agent("+22670911002")


@pytest.fixture
def paid_order(logged, order):  # noqa: F811
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(logged, payment)
    order.refresh_from_db()
    assert order.status == OS.PAID
    return order


def _refund(order, by, amount, key="k1", mode="credit", proof=""):  # noqa: F811
    return operations.request_refund(
        order, amount=amount, mode=mode, reason="Article manquant", by=by, key=key, proof=proof
    )


def refund_validated(order, by, amount, key="k1", mode="credit", proof=""):  # noqa: F811
    """Demandé par `by`, puis validé par une autre personne (RG-ACC-04) : le remboursement est fait."""
    op = _refund(order, by, amount, key=key, mode=mode, proof=proof)
    checker = User.objects.filter(phone="+22670911099").first() or _agent("+22670911099", allowed=False)
    operations.approve(op, by=checker)
    op.refresh_from_db()
    return op


def test_small_refund_also_waits_for_a_second_person(paid_order, anna, bruno, shopper):  # noqa: F811
    """RG-ACC-04 : même 2 000 FCFA attendent une seconde personne ; rien n'est rendu avant."""
    op = _refund(paid_order, anna, 2_000)
    assert op.status == OP.Status.REQUESTED and Credit.balance(shopper) == 0
    operations.approve(op, by=bruno)
    op.refresh_from_db()
    assert op.status == OP.Status.DONE and op.decided_by == bruno
    assert Credit.balance(shopper) == 2_000
    assert services.held(paid_order) == 12_005 - 2_000
    assert paid_order.payments.get(kind="order").status == PS.PARTLY_REFUNDED
    operations.approve(_refund(paid_order, anna, 10_005, key="k2", mode="manual", proof="OM-1"), by=bruno)
    assert paid_order.payments.get(kind="order").status == PS.REFUNDED
    assert services.held(paid_order) == 0


def test_refund_above_what_was_paid_is_refused(paid_order, anna):  # noqa: F811
    with pytest.raises(services.PaymentError, match="remboursable"):
        _refund(paid_order, anna, 12_010)
    assert not ManualOperation.objects.exists()


def test_double_refund_is_refused(paid_order, anna):  # noqa: F811
    _refund(paid_order, anna, 12_005, key="a")
    with pytest.raises(services.PaymentError, match="remboursable"):
        _refund(paid_order, anna, 5, key="b")


def test_same_key_twice_makes_one_refund(paid_order, anna, bruno, shopper):  # noqa: F811
    first = _refund(paid_order, anna, 3_000, key="meme-cle")
    again = _refund(paid_order, anna, 3_000, key="meme-cle")
    assert first.pk == again.pk and ManualOperation.objects.count() == 1
    operations.approve(first, by=bruno)
    assert Credit.balance(shopper) == 3_000


def test_no_permission_no_refund(paid_order):  # noqa: F811
    with pytest.raises(services.PaymentError, match="droit"):
        _refund(paid_order, _agent("+22670911009", allowed=False), 1_000)
    with pytest.raises(services.PaymentError, match="droit"):
        services.cancel_and_refund(paid_order, by=None, mode="credit", reason="x")


def test_refund_needs_another_person(paid_order, anna, bruno, shopper):  # noqa: F811
    op = _refund(paid_order, anna, 12_005)
    assert op.status == OP.Status.REQUESTED and Credit.balance(shopper) == 0
    # La somme est réservée : une autre demande ne peut pas la rendre une seconde fois.
    with pytest.raises(services.PaymentError, match="remboursable"):
        _refund(paid_order, bruno, 5, key="k2")
    with pytest.raises(services.PaymentError, match="autre personne"):
        operations.approve(op, by=anna)
    operations.approve(op, by=bruno)
    op.refresh_from_db()
    assert op.status == OP.Status.DONE and op.decided_by == bruno
    assert Credit.balance(shopper) == 12_005
    with pytest.raises(services.PaymentError, match="déjà été traitée"):
        operations.approve(op, by=bruno)


def test_database_refuses_self_approval(paid_order, anna):  # noqa: F811
    from django.db import IntegrityError, transaction

    op = _refund(paid_order, anna, 1_000)
    with pytest.raises(IntegrityError), transaction.atomic():
        ManualOperation.objects.filter(pk=op.pk).update(decided_by=anna)


def test_rejected_request_frees_the_amount(paid_order, anna, bruno):  # noqa: F811
    op = _refund(paid_order, anna, 12_005)
    with pytest.raises(services.PaymentError, match="pourquoi"):
        operations.reject(op, by=bruno)
    with pytest.raises(services.PaymentError, match="autre personne"):
        operations.reject(op, by=anna, reason="Erreur")
    operations.reject(op, by=bruno, reason="Montant à revoir")
    assert operations.refundable(paid_order) == 12_005


def test_cancellation_waits_for_validation(paid_order, anna, bruno, shopper):  # noqa: F811
    assert services.cancel_and_refund(paid_order, by=anna, mode="credit", reason="Rupture") == 12_005
    paid_order.refresh_from_db()
    # En attente de la seconde personne : « En remboursement », pas encore d'avoir.
    assert paid_order.status == OS.REFUNDING and Credit.balance(shopper) == 0
    assert not paid_order.invoice.credit_notes.exists()
    operations.approve(paid_order.manual_operations.get(), by=bruno)
    paid_order.refresh_from_db()
    assert Credit.balance(shopper) == 12_005 and paid_order.status == OS.REFUNDED
    assert paid_order.invoice.credit_notes.get().amount_xof == 12_005


def test_cash_collection_needs_proof_and_a_second_person(order, anna, bruno):  # noqa: F811
    with pytest.raises(services.PaymentError, match="preuve"):
        operations.request_cash(order, amount=12_001, reason="Payé en agence", proof="", by=anna, key="c1")
    with pytest.raises(services.PaymentError, match="reste à payer"):
        operations.request_cash(
            order, amount=5_000, reason="Payé en agence", proof="Reçu 12", by=anna, key="c1"
        )
    op = operations.request_cash(
        order, amount=12_001, reason="Payé en agence", proof="Reçu 12", by=anna, key="c1"
    )
    order.refresh_from_db()
    assert op.status == OP.Status.REQUESTED and order.status == OS.PENDING_PAYMENT
    with pytest.raises(services.PaymentError, match="autre personne"):
        operations.approve(op, by=anna)
    operations.approve(op, by=bruno)
    order.refresh_from_db()
    assert order.status == OS.PAID
    entry = LedgerEntry.objects.get(kind=LedgerEntry.Kind.CASH)
    assert entry.amount_xof == 12_001 and entry.step == "order" and entry.created_by == bruno
    assert AuditLog.objects.filter(action="payment").exists()


def test_admin_form_goes_through_the_services(client, paid_order, shopper):  # noqa: F811
    from apps.comptes.tests.outils import login_team

    login_team(client, User.objects.create_superuser(phone="+22670911077", password="pw-solide-123"))
    data = {
        "order": paid_order.pk,
        "kind": "refund",
        "mode": "credit",
        "amount_xof": 99_999,
        "reason": "Geste commercial",
        "proof": "",
        "cle": "cle-admin",
    }
    response = client.post("/admin/payments/manualoperation/add/", data)
    assert response.status_code == 200 and "remboursable" in response.content.decode()
    data["amount_xof"] = 1_000
    assert client.post("/admin/payments/manualoperation/add/", data).status_code == 302
    assert client.post("/admin/payments/manualoperation/add/", data).status_code in (200, 302)
    # Une seule demande, qui attend une seconde personne (RG-ACC-04) : rien n'est encore rendu.
    op = ManualOperation.objects.get()
    assert op.status == OP.Status.REQUESTED and Credit.balance(shopper) == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_credit_use_never_goes_negative(client, shopper):  # noqa: F811
    """Deux commandes payées en même temps avec le même avoir : il n'est utilisé qu'une fois."""
    Credit.objects.create(client=shopper, amount_xof=12_005, reason="Avoir de test")
    orders = [_new_order(shopper) for _ in range(2)]
    errors = []

    def pay(target):
        try:
            services.start_payment(target, operator="orange", by=shopper, urls_for=lambda p: {})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=pay, args=(o,)) for o in orders]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert Credit.balance(shopper) == 0
    assert sum(services.credit_used(o, "order") for o in orders) == 12_005


def _new_order(client_user):
    return Order.objects.create(
        client=client_user,
        contact_name="Awa",
        contact_phone=client_user.phone,
        subtotal_xof=12_001,
        total_xof=12_001,
    )


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"key": ""}, "rechargez"),
        ({"key": "x" * 65}, "rechargez"),
        ({"reason": " "}, "motif"),
        ({"mode": "cheque"}, "inconnu"),
        ({"mode": "manual", "proof": ""}, "preuve"),
        ({"amount": 0}, "entier positif"),
        ({"amount": "100"}, "entier positif"),
    ],
)
def test_refund_request_is_validated(paid_order, anna, fields, message):  # noqa: F811
    data = {"amount": 1_000, "mode": "credit", "reason": "Article manquant", "by": anna, "key": "k"}
    data.update(fields)
    with pytest.raises(services.PaymentError, match=message):
        operations.request_refund(paid_order, **data)


def test_key_of_another_order_is_refused(paid_order, anna, shopper):  # noqa: F811
    _refund(paid_order, anna, 1_000, key="partagee")
    other = Order.objects.create(
        client=shopper,
        contact_name="Awa",
        contact_phone=shopper.phone,
        subtotal_xof=10,
        total_xof=10,
    )
    with pytest.raises(services.PaymentError, match="autre commande"):
        _refund(other, anna, 1_000, key="partagee")


def test_cash_is_refused_when_nothing_is_due_or_already_requested(paid_order, order, anna):  # noqa: F811
    with pytest.raises(services.PaymentError, match="Aucun paiement"):
        operations.request_cash(paid_order, amount=1, reason="r", proof="p", by=anna, key="c1")
    paid_order.refresh_from_db()


def test_second_cash_request_waits_for_the_first(order, anna):  # noqa: F811
    operations.request_cash(order, amount=12_001, reason="Agence", proof="Reçu 1", by=anna, key="c1")
    with pytest.raises(services.PaymentError, match="attend déjà"):
        operations.request_cash(order, amount=12_001, reason="Agence", proof="Reçu 2", by=anna, key="c2")


def test_cash_request_goes_stale_if_the_order_changes(order, anna, bruno, logged):  # noqa: F811
    op = operations.request_cash(order, amount=12_001, reason="Agence", proof="Reçu 1", by=anna, key="c1")
    Order.objects.filter(pk=order.pk).update(status=OS.CANCELLED)
    with pytest.raises(services.PaymentError, match="refaites"):
        operations.approve(op, by=bruno)
    op.refresh_from_db()
    assert op.status == OP.Status.REQUESTED


def test_tasks_call_the_services(monkeypatch):
    from apps.paiements import tasks

    monkeypatch.setattr(services, "reconcile", lambda: "r")
    monkeypatch.setattr(services, "daily_check", lambda: "d")
    assert tasks.reconcile_payments() == "r" and tasks.daily_payment_check() == "d"


def test_nobody_settles_alone_even_an_administrator(paid_order, shopper):  # noqa: F811
    """RG-ACC-04 remplace l'ancien réglage « un seul administrateur exécute seul »."""
    admin = User.objects.create_superuser(phone="+22670911078", password="pw-solide-123")
    op = _refund(paid_order, admin, 12_005)
    with pytest.raises(services.PaymentError, match="autre personne"):
        operations.approve(op, by=admin)
    assert Credit.balance(shopper) == 0
    assert AuditLog.objects.filter(action="refund").count() == 1  # la demande, pas d'exécution


def test_cash_also_waits_for_a_second_person(anna, bruno):
    client_user = User.objects.create_user(phone="+22670911050")
    target = _new_order(client_user)
    op = operations.request_cash(target, amount=12_001, reason="Agence", proof="Reçu 7", by=anna, key="solo")
    target.refresh_from_db()
    assert op.status == OP.Status.REQUESTED and target.status == OS.PENDING_PAYMENT
    operations.approve(op, by=bruno)
    target.refresh_from_db()
    assert target.status == OS.PAID


def test_requesting_does_not_give_the_right_to_validate(paid_order, anna):  # noqa: F811
    clerk = _agent("+22670911010", validate=False)
    op = _refund(paid_order, anna, 1_000)
    with pytest.raises(services.PaymentError, match="droit de valider"):
        operations.approve(op, by=clerk)
    with pytest.raises(services.PaymentError, match="droit de valider"):
        operations.reject(op, by=clerk, reason="Non")
