"""Page de retour : lit la base, ne valide rien, se rafraîchit un temps, vérification limitée."""

from datetime import timedelta

from django.utils import timezone

from apps.commandes.models import Order
from apps.paiements import providers
from apps.paiements.models import Payment

from .test_paiements import _clean_cache, _pending, _start, logged, order, shopper  # noqa: F401

OS = Order.Status
PS = Payment.Status


def test_forged_success_parameters_change_nothing(logged, order):  # noqa: F811
    _start(logged, order)
    payment = _pending(order)
    url = f"/paiement/{payment.reference}/"
    logged.get(url, {"status": "success", "cpm_result": "00", "amount": payment.amount_xof})
    logged.post(url, {"status": "ACCEPTED", "transaction_id": payment.reference})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.PENDING and order.status == OS.PENDING_DEPOSIT


def test_page_stops_refreshing_after_a_while(logged, order):  # noqa: F811
    _start(logged, order)
    payment = _pending(order)
    url = f"/paiement/{payment.reference}/"
    assert 'hx-trigger="every 3s"' in logged.get(url).content.decode()
    Payment.objects.filter(pk=payment.pk).update(created_at=timezone.now() - timedelta(minutes=11))
    html = logged.get(url).content.decode()
    assert 'hx-trigger="every 3s"' not in html and "Vérifier maintenant" in html


def test_check_now_uses_the_aggregator_and_is_rate_limited(logged, order, monkeypatch):  # noqa: F811
    _start(logged, order)
    payment = _pending(order)
    calls = []
    real_check = providers.SimulatedProvider.check
    monkeypatch.setattr(
        providers.SimulatedProvider, "check", lambda self, p: calls.append(1) or real_check(self, p)
    )
    providers.SimulatedProvider.set_outcome(payment, providers.PENDING)
    check = f"/paiement/{payment.reference}/verifier/"
    logged.post(check)
    logged.post(check)  # trop tôt : pas de nouvel appel
    assert len(calls) == 1
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    from django.core.cache import cache

    cache.delete(f"paiement-verif:{payment.pk}")
    html = logged.post(check, HTTP_HX_REQUEST="true").content.decode()
    assert "reçu. Merci" in html
    order.refresh_from_db()
    assert order.status == OS.DEPOSIT_PAID


def test_check_now_is_for_the_owner_only(client, logged, order):  # noqa: F811
    from apps.comptes.models import User

    _start(logged, order)
    payment = _pending(order)
    client.force_login(User.objects.create_user(phone="+22670900055"))
    assert client.post(f"/paiement/{payment.reference}/verifier/").status_code == 404


def test_mismatch_is_explained_to_the_client(logged, order):  # noqa: F811
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED, amount=100)
    logged.post("/paiement/notification/simulated/", {"reference": payment.reference})
    html = logged.get(f"/paiement/{payment.reference}/").content.decode()
    assert "ne correspond pas" in html and "pas perdu" in html
