"""Rapprochement quotidien et alertes au tableau de bord."""

from apps.commandes.models import Order
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from apps.paiements import providers, services
from apps.paiements.models import LedgerEntry, Payment, PaymentAlert

from .test_paiements import _clean_cache, _notify, _pending, _start, logged, order, shopper  # noqa: F401

OS = Order.Status
PS = Payment.Status
A = PaymentAlert.Kind


def _paid(logged, order):  # noqa: F811
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(logged, payment)
    payment.refresh_from_db()
    assert payment.status == PS.SUCCEEDED
    return payment


def test_matching_payments_raise_no_alert(logged, order):  # noqa: F811
    _paid(logged, order)
    stats = services.daily_check()
    assert stats == {"checked": 1, "alerts": 0, "errors": 0}
    assert not PaymentAlert.objects.exists()


def test_aggregator_disagreement_is_flagged(logged, order):  # noqa: F811
    payment = _paid(logged, order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED, amount=payment.amount_xof - 5)
    services.daily_check()
    alert = PaymentAlert.objects.get(kind=A.RECONCILIATION)
    assert alert.payment == payment and "XOF" in alert.message


def test_payment_no_longer_confirmed_is_flagged(logged, order):  # noqa: F811
    payment = _paid(logged, order)
    providers.SimulatedProvider.set_outcome(payment, providers.REFUSED)
    services.daily_check()
    assert "ne le confirme plus" in PaymentAlert.objects.get(kind=A.RECONCILIATION).message


def test_succeeded_payment_with_order_left_behind_is_flagged(logged, order):  # noqa: F811
    _paid(logged, order)
    Order.objects.filter(pk=order.pk).update(status=OS.PENDING_DEPOSIT)  # simulation d'un bug
    services.daily_check()
    assert PaymentAlert.objects.filter(kind=A.ORDER_NOT_UPDATED).count() == 1


def test_aggregator_unreachable_is_one_alert(logged, order, monkeypatch):  # noqa: F811
    _paid(logged, order)

    def down(self, payment):
        raise providers.ProviderError("indisponible")

    monkeypatch.setattr(providers.SimulatedProvider, "check", down)
    assert services.daily_check()["errors"] == 1
    services.daily_check()
    assert PaymentAlert.objects.filter(kind=A.PROVIDER_DOWN).count() == 1
    assert LedgerEntry.objects.filter(kind=LedgerEntry.Kind.COLLECTION).count() == 1


def test_task_is_scheduled_every_night(settings):
    tasks = [entry["task"] for entry in settings.CELERY_BEAT_SCHEDULE.values()]
    assert "apps.paiements.tasks.daily_payment_check" in tasks


def test_dashboard_shows_open_alerts_and_ledger_totals(client, logged, order):  # noqa: F811
    payment = _paid(logged, order)
    PaymentAlert.objects.create(kind=A.MISMATCH, payment=payment, message="Montant reçu 100 au lieu de 12005")
    PaymentAlert.objects.create(kind=A.BAD_SIGNATURE, message="ancienne", resolved_at=payment.paid_at)
    login_team(client, User.objects.create_superuser(phone="+22670888077", password="pw-solide-123"))
    html = client.get("/admin/tableau-de-bord/").content.decode()
    assert "Alertes de paiement à traiter (1)" in html
    assert "Montant reçu 100 au lieu de 12005" in html and "ancienne" not in html
    assert "12 005" in html
