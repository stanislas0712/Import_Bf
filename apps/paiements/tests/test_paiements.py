"""Paiements Mobile Money : parcours, notifications, anomalies, avoirs, remboursements."""

import secrets
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from apps.commandes.models import Order, OrderStatusLog
from apps.comptes.models import User
from apps.comptes.tests.outils import client_verifie
from apps.journal.models import AuditLog
from apps.paiements import providers, services
from apps.paiements.models import Credit, Payment, PaymentAlert

OS = Order.Status
PS = Payment.Status


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()


@pytest.fixture
def shopper(db):
    return client_verifie("+22670900001")


@pytest.fixture
def order(shopper):
    return Order.objects.create(
        client=shopper,
        contact_name="Awa",
        contact_phone=shopper.phone,
        subtotal_xof=12_001,
        total_xof=12_001,
    )


@pytest.fixture
def logged(client, shopper):
    client.force_login(shopper)
    return client


def _start(client, order, operator="orange", key=None, **extra):
    data = {"operator": operator, "cle": key or secrets.token_urlsafe(8), **extra}
    return client.post(f"/paiement/commande/{order.number}/", data)


def _pending(order):
    return order.payments.get(status=PS.PENDING)


def _notify(client, payment):
    return client.post("/paiement/notification/simulated/", {"reference": payment.reference})


# --- Parcours nominal ------------------------------------------------------------


def test_single_payment_flow_with_simulated_provider(logged, order):
    response = _start(logged, order)
    payment = _pending(order)
    assert response.status_code == 302 and response.url == f"/paiement/simulation/{payment.reference}/"
    assert payment.kind == Payment.Kind.ORDER and payment.operator == "orange"
    assert payment.amount_xof == 12_005  # arrondi au multiple de 5 supérieur
    page = logged.get(f"/paiement/{payment.reference}/")
    assert "en cours de confirmation" in page.content.decode()

    logged.post(f"/paiement/simulation/{payment.reference}/", {"decision": "accept"})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.SUCCEEDED and payment.paid_at
    assert order.status == OS.PAID
    assert "reçu" in logged.get(f"/paiement/{payment.reference}/").content.decode()
    assert order.invoice.total_xof == 12_001  # facture émise au paiement


@pytest.mark.parametrize("status", [OS.PAID, OS.PROCESSING, OS.AWAITING_DELIVERY, OS.DELIVERED])
def test_nothing_left_to_pay_once_the_order_is_paid(logged, order, status):
    """Paiement unique : aucun solde n'est demandé, même à l'arrivée au Burkina."""
    order.status = status
    order.save()
    response = _start(logged, order)
    assert response.status_code == 302
    assert not order.payments.exists()


# --- Le retour navigateur ne valide rien --------------------------------------------


def test_browser_return_never_validates_a_payment(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)  # payé chez l'agrégateur
    logged.get(f"/paiement/{payment.reference}/")
    logged.post(f"/paiement/{payment.reference}/")  # retour en POST de l'agrégateur
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.PENDING and order.status == OS.PENDING_PAYMENT


def test_return_in_post_switches_to_get_to_keep_the_session(client, logged, order):
    _start(logged, order)
    payment = _pending(order)
    response = client.post(f"/paiement/{payment.reference}/", {"transaction_id": payment.reference})
    assert response.status_code == 302 and response.url == f"/paiement/{payment.reference}/"


# --- Notifications : rejeu, montant faux, refus -----------------------------------------


def test_replayed_notification_credits_only_once(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    for _ in range(3):
        assert _notify(logged, payment).status_code == 200
    assert OrderStatusLog.objects.filter(order=order, to_status=OS.PAID).count() == 1
    assert AuditLog.objects.filter(action="payment", changes__status__1=PS.SUCCEEDED).count() == 1
    assert Credit.balance(order.client) == 0


def test_wrong_amount_is_an_anomaly_not_a_payment(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED, amount=100)
    _notify(logged, payment)
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.MISMATCH and payment.confirmed_amount_xof == 100
    assert order.status == OS.PENDING_PAYMENT and not order.ledger.exists()
    assert PaymentAlert.objects.get(kind=PaymentAlert.Kind.MISMATCH, payment=payment)


def test_refused_payment_leaves_the_order_waiting(logged, order):
    _start(logged, order)
    payment = _pending(order)
    logged.post(f"/paiement/simulation/{payment.reference}/", {"decision": "refuse"})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.FAILED and order.status == OS.PENDING_PAYMENT
    assert "pas abouti" in logged.get(f"/paiement/{payment.reference}/").content.decode()


def test_second_click_resumes_the_same_attempt(logged, order):
    first = _start(logged, order)
    second = _start(logged, order)
    assert order.payments.count() == 1 and first["Location"] == second["Location"]


def test_payment_confirmed_after_the_step_was_settled_becomes_a_credit(logged, order):
    _start(logged, order)
    first = _pending(order)
    Payment.objects.filter(pk=first.pk).update(status=PS.EXPIRED)  # tentative abandonnée
    _start(logged, order)
    second = _pending(order)
    for payment in (second, first):  # le client valide aussi l'ancienne, en retard
        providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
        services.confirm_payment(payment.reference, source="test")
    order.refresh_from_db()
    first.refresh_from_db()
    assert order.status == OS.PAID and first.credited
    assert Credit.balance(order.client) == first.amount_xof
    assert services.held(order) == second.amount_xof  # l'argent en trop a quitté la commande


def test_unknown_reference_and_get_ping(client, db):
    assert client.get("/paiement/notification/simulated/").status_code == 200
    assert client.post("/paiement/notification/simulated/", {"reference": "PAYNOPE"}).status_code == 400


def test_provider_down_during_notification_asks_for_a_retry(logged, order, monkeypatch):
    _start(logged, order)
    payment = _pending(order)

    def down(self, p):
        raise providers.ProviderError("injoignable")

    monkeypatch.setattr(providers.SimulatedProvider, "check", down)
    assert _notify(logged, payment).status_code == 503
    payment.refresh_from_db()
    assert payment.status == PS.PENDING


# --- CinetPay (appels réseau simulés) ----------------------------------------------


@pytest.fixture
def cinetpay(settings, monkeypatch):
    settings.PAYMENT_PROVIDER = "cinetpay"
    settings.SITE_URL = "https://importfaso.test"
    settings.CINETPAY_API_KEY = "cle-api"
    settings.CINETPAY_SITE_ID = "123456"
    settings.CINETPAY_SECRET_KEY = "secret-hmac"
    calls = []
    answers = {}

    def fake_post(self, path, payload):
        calls.append((path, payload))
        return answers[path](payload)

    monkeypatch.setattr(providers.CinetPayProvider, "_post", fake_post)
    return calls, answers


def _accepted(amount):
    def answer(payload):
        return {
            "code": "00",
            "message": "SUCCES",
            "data": {
                "amount": str(amount),
                "currency": "XOF",
                "status": "ACCEPTED",
                "payment_method": "OMBF",
            },
        }

    return answer


def test_cinetpay_initiation_redirects_to_its_payment_page(logged, order, cinetpay):
    calls, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/payment/abc", "payment_token": "tok"},
    }
    response = _start(logged, order)
    assert response.url == "https://checkout.cinetpay.com/payment/abc"
    path, payload = calls[0]
    assert payload["amount"] == 12_005 and payload["currency"] == "XOF"
    assert payload["notify_url"].endswith("/paiement/notification/cinetpay/")
    payment = _pending(order)
    assert payment.provider == "cinetpay"
    assert "cle-api" not in str(payment.raw_response)


def test_cinetpay_redirect_to_another_host_is_refused(logged, order, cinetpay):
    _, answers = cinetpay
    answers["/payment"] = lambda p: {"code": "201", "data": {"payment_url": "https://evil.example/pay"}}
    response = _start(logged, order)
    assert response.status_code == 302 and response.url.endswith(f"/compte/commandes/{order.number}/")
    assert order.payments.get().status == PS.FAILED


def _cinetpay_notification(client, payment, *, token=None):
    data = {"cpm_site_id": "123456", "cpm_trans_id": payment.reference, "cpm_amount": str(payment.amount_xof)}
    token = token if token is not None else providers.CinetPayProvider().expected_token(data)
    return client.post("/paiement/notification/cinetpay/", data, headers={"x-token": token})


def test_cinetpay_notification_with_bad_token_is_rejected(logged, order, cinetpay):
    _, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/x"},
    }
    _start(logged, order)
    payment = _pending(order)
    assert _cinetpay_notification(logged, payment, token="faux").status_code == 400
    payment.refresh_from_db()
    assert payment.status == PS.PENDING


def test_cinetpay_valid_notification_is_rechecked_with_the_api(logged, order, cinetpay):
    calls, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/x"},
    }
    _start(logged, order)
    payment = _pending(order)
    answers["/payment/check"] = _accepted(payment.amount_xof)
    assert _cinetpay_notification(logged, payment).status_code == 200
    assert calls[-1] == ("/payment/check", {"transaction_id": payment.reference})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.SUCCEEDED and payment.operator == "orange"
    assert order.status == OS.PAID


def test_cinetpay_notification_alone_is_not_trusted(logged, order, cinetpay):
    """Notification authentique mais l'API dit « en attente » : rien n'est validé."""
    _, answers = cinetpay
    answers["/payment"] = lambda p: {
        "code": "201",
        "data": {"payment_url": "https://checkout.cinetpay.com/x"},
    }
    _start(logged, order)
    payment = _pending(order)
    answers["/payment/check"] = lambda p: {"code": "662", "data": {"status": "WAITING_FOR_CUSTOMER"}}
    _cinetpay_notification(logged, payment)
    order.refresh_from_db()
    assert order.status == OS.PENDING_PAYMENT


# --- Droits d'accès --------------------------------------------------------------


def test_another_client_cannot_pay_or_see_the_payment(client, logged, order):
    _start(logged, order)
    payment = _pending(order)
    client.force_login(client_verifie("+22670900002"))
    assert _start(client, order).status_code == 404
    assert client.get(f"/paiement/{payment.reference}/").status_code == 404
    assert client.get(f"/paiement/simulation/{payment.reference}/").status_code == 404


def test_simulated_provider_is_unavailable_in_production(logged, order, settings):
    _start(logged, order)
    payment = _pending(order)
    settings.DEBUG = False
    settings.PAYMENT_ALLOW_SIMULATED = False
    with pytest.raises(ImproperlyConfigured):
        providers.get_provider("simulated")
    assert logged.get(f"/paiement/simulation/{payment.reference}/").status_code == 404
    assert _notify(logged, payment).status_code == 400


# --- Avoirs -------------------------------------------------------------------


def test_credit_covering_the_order_pays_it_directly(logged, order, shopper):
    Credit.objects.create(client=shopper, amount_xof=15_000, reason="Remboursement")
    response = _start(logged, order)
    order.refresh_from_db()
    assert response.status_code == 302 and order.status == OS.PAID
    assert not order.payments.exists()
    assert Credit.balance(shopper) == 15_000 - 12_001


def test_partial_credit_is_restored_when_the_payment_fails(logged, order, shopper):
    Credit.objects.create(client=shopper, amount_xof=2_000, reason="Remboursement")
    _start(logged, order)
    payment = _pending(order)
    assert payment.amount_xof == 10_005  # 12 001 − 2 000, arrondi à 5
    assert Credit.balance(shopper) == 0
    logged.post(f"/paiement/simulation/{payment.reference}/", {"decision": "refuse"})
    assert Credit.balance(shopper) == 2_000


# --- Réconciliation -----------------------------------------------------------------


def test_reconciliation_confirms_missed_notifications_and_expires_old_payments(logged, order, settings):
    _start(logged, order)
    paid = _pending(order)
    providers.SimulatedProvider.set_outcome(paid, providers.ACCEPTED)
    Payment.objects.filter(pk=paid.pk).update(created_at=timezone.now() - timedelta(minutes=5))

    other = Order.objects.create(
        client=order.client, contact_name="A", contact_phone="x", subtotal_xof=5, total_xof=5
    )
    _start(logged, other)
    stale = _pending(other)
    Payment.objects.filter(pk=stale.pk).update(
        created_at=timezone.now() - timedelta(minutes=settings.PAYMENT_EXPIRY_MINUTES + 1)
    )

    stats = services.reconcile()
    paid.refresh_from_db()
    stale.refresh_from_db()
    assert paid.status == PS.SUCCEEDED and stale.status == PS.EXPIRED
    assert stats["expired"] == 1


# --- Remboursements -----------------------------------------------------------------


@pytest.fixture
def paid_order(logged, order):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(logged, payment)
    order.refresh_from_db()
    return order


def _refunder(phone="+22670900003"):
    from django.contrib.auth.models import Permission

    agent = User.objects.create_user(phone=phone, role=User.Role.MANAGER, is_staff=True)
    agent.user_permissions.add(Permission.objects.get(codename="peut_rembourser"))
    return User.objects.get(pk=agent.pk)  # cache des droits vidé


def _validate_pending(order, phone="+22670900004"):
    """RG-ACC-04 (lot 8) : une seconde personne valide les remboursements demandés."""
    from django.contrib.auth.models import Permission

    from apps.paiements import operations

    checker = User.objects.create_user(phone=phone, role=User.Role.MANAGER, is_staff=True)
    checker.user_permissions.add(Permission.objects.get(codename="peut_valider_remboursement"))
    checker = User.objects.get(pk=checker.pk)
    for op in order.manual_operations.filter(status="requested"):
        operations.approve(op, by=checker)


def test_refund_as_credit(paid_order, shopper):
    agent = _refunder()
    amount = services.cancel_and_refund(
        paid_order, by=agent, mode="credit", reason="Rupture chez la fournisseuse"
    )
    paid_order.refresh_from_db()
    assert amount == 12_005
    # Lot 8 (RG-ACC-04) : « En remboursement » jusqu'à la validation par une autre personne.
    assert paid_order.status == OS.REFUNDING and Credit.balance(shopper) == 0
    _validate_pending(paid_order)
    paid_order.refresh_from_db()
    assert paid_order.status == OS.REFUNDED  # « En remboursement » puis « Remboursée »
    assert Credit.balance(shopper) == 12_005
    note = paid_order.invoice.credit_notes.get()
    assert note.amount_xof == 12_005 and note.mode == "credit" and note.number.startswith("AV-")
    assert paid_order.payments.get(kind="order").status == PS.REFUNDED
    assert AuditLog.objects.filter(action="refund").exists()


def test_manual_refund_requires_a_proof(paid_order):
    agent = _refunder()
    with pytest.raises(services.PaymentError, match="preuve"):
        services.cancel_and_refund(paid_order, by=agent, mode="manual", reason="Rupture")
    services.cancel_and_refund(paid_order, by=agent, mode="manual", reason="Rupture", proof="OM-REF-778899")
    _validate_pending(paid_order)
    refund = paid_order.payments.get(kind="refund")
    assert refund.amount_xof == 12_005 and refund.provider_reference == "OM-REF-778899"


def test_no_refund_after_purchase_in_china(logged, order):
    """E3 : « En traitement » couvre l'achat ; une mission achetée ferme l'annulation simple."""
    from datetime import date

    from apps.achats.models import MissionAllocation, MissionLine, PurchaseMission
    from apps.achats.tests.conftest import make_product
    from apps.commandes.models import OrderItem
    from apps.comptes.models import User

    supplier = User.objects.create_user(phone="+8613800777001", role=User.Role.SUPPLIER)
    product = make_product(supplier)
    item = OrderItem.objects.create(
        order=order, product=product, product_name=product.name, unit_price_xof=3_000, quantity=2
    )
    _start(logged, order)  # les lignes sont figées dès le paiement : l'article est ajouté avant
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(logged, payment)
    Order.objects.filter(pk=order.pk).update(status=OS.PROCESSING)
    paid_order = Order.objects.get(pk=order.pk)
    mission = PurchaseMission.objects.create(
        supplier=supplier, created_by=supplier, status="purchased", deadline=date.today()
    )
    line = MissionLine.objects.create(
        mission=mission,
        product=item.product,
        product_label="x",
        quantity=item.quantity,
        reference_price_cny=1,
        quantity_purchased=item.quantity,
    )
    MissionAllocation.objects.create(mission_line=line, order_item=item, quantity=item.quantity)
    with pytest.raises(services.PaymentError, match="avant l’achat"):
        services.cancel_and_refund(paid_order, by=_refunder(), mode="credit", reason="Changement d'avis")


def test_rounding_to_5():
    assert [services.round_up_5(n) for n in (0, 1, 5, 6, 12_001)] == [0, 5, 5, 10, 12_005]


def test_csp_allows_the_payment_page_redirect(client, db):
    assert "form-action 'self' https://checkout.cinetpay.com" in client.get("/")["Content-Security-Policy"]


# --- Administration -----------------------------------------------------------------


@pytest.fixture
def team(client, db):
    from apps.comptes.tests.outils import login_team

    return login_team(client, User.objects.create_superuser(phone="+22670900009", password="pw-solide-123"))


def test_admin_cannot_mark_an_order_paid_by_hand(team, order):
    actions = team.get("/admin/orders/order/").context["action_form"].fields["action"].choices
    names = {name for name, _ in actions}
    assert "to_paid" not in names and "to_delivered" not in names
    team.post("/admin/orders/order/", {"action": "to_paid", "_selected_action": [order.pk]})
    order.refresh_from_db()
    assert order.status == OS.PENDING_PAYMENT


def test_admin_cannot_simply_cancel_a_paid_order(paid_order, team):
    team.post("/admin/orders/order/", {"action": "to_cancelled", "_selected_action": [paid_order.pk]})
    paid_order.refresh_from_db()
    assert paid_order.status == OS.PAID


def test_admin_cancel_and_refund_as_credit(paid_order, shopper, team):
    data = {"action": "cancel_and_refund", "_selected_action": [paid_order.pk]}
    assert team.post("/admin/orders/order/", data).status_code == 200  # formulaire
    data.update({"apply": "1", "mode": "credit", "reason": "Rupture de stock", "proof": ""})
    assert team.post("/admin/orders/order/", data).status_code == 302
    paid_order.refresh_from_db()
    assert paid_order.status == OS.REFUNDING and Credit.balance(shopper) == 0  # RG-ACC-04
    _validate_pending(paid_order)
    paid_order.refresh_from_db()
    assert paid_order.status == OS.REFUNDED
    assert Credit.balance(shopper) == 12_005


def test_payments_and_credits_are_read_only_in_admin(paid_order, team):
    payment = paid_order.payments.get()
    assert team.get(f"/admin/payments/payment/{payment.pk}/change/").status_code == 200
    team.post(f"/admin/payments/payment/{payment.pk}/change/", {"amount_xof": 1})
    payment.refresh_from_db()
    assert payment.amount_xof == 12_005
    assert team.get("/admin/payments/payment/add/").status_code == 403


def test_order_page_offers_mobile_money_payment(logged, order):
    html = logged.get(f"/compte/commandes/{order.number}/").content.decode()
    assert f"/paiement/commande/{order.number}/" in html
    # Récapitulatif avant paiement : montant exact, numéro du compte masqué, clé du formulaire.
    assert (
        "Payer 12\u202f005\u00a0FCFA</button>" in html
        and "Paiement unique" in html
        and "+226 •• •• •• 01" in html
    )
    assert 'name="cle" value="' in html and "data-submit-once" in html
    assert "payer-simulation" not in html


# --- Annulation et retards : l'avoir et l'argent du client ne se perdent jamais ---------


def _cancel_in_admin(team, order):
    team.post("/admin/orders/order/", {"action": "to_cancelled", "_selected_action": [order.pk]})
    order.refresh_from_db()


def test_cancelling_an_unpaid_order_gives_back_the_reserved_credit(order, shopper, team):
    Credit.objects.create(client=shopper, amount_xof=2_000, reason="Remboursement")
    payment, _ = services.start_payment(order, operator="orange", by=shopper, urls_for=lambda p: {})
    assert Credit.balance(shopper) == 0
    _cancel_in_admin(team, order)
    assert order.status == OS.CANCELLED and Credit.balance(shopper) == 2_000
    # Le paiement en cours échoue ensuite : l'avoir n'est pas rendu une seconde fois.
    providers.SimulatedProvider.set_outcome(payment, providers.REFUSED)
    services.confirm_payment(payment.reference, source="test")
    assert Credit.balance(shopper) == 2_000


def test_order_paid_with_credit_cannot_be_simply_cancelled(order, shopper, team):
    Credit.objects.create(client=shopper, amount_xof=15_000, reason="Remboursement")
    services.start_payment(order, operator="orange", by=shopper, urls_for=lambda p: {})
    _cancel_in_admin(team, order)
    assert order.status == OS.PAID


def _expired(order, shopper):
    payment, _ = services.start_payment(order, operator="orange", by=shopper, urls_for=lambda p: {})
    services.reconcile(timezone.now() + timedelta(days=1))
    payment.refresh_from_db()
    assert payment.status == PS.EXPIRED
    return payment


def test_payment_accepted_after_expiry_is_still_counted(client, order, shopper):
    payment = _expired(order, shopper)
    _notify(client, payment)  # toujours rien chez l'agrégateur : reste expiré
    payment.refresh_from_db()
    assert payment.status == PS.EXPIRED
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    for _ in range(2):
        _notify(client, payment)
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == PS.SUCCEEDED and order.status == OS.PAID
    assert Credit.balance(shopper) == 0


def test_late_payment_that_no_longer_covers_the_step_becomes_a_credit(client, order, shopper):
    Credit.objects.create(client=shopper, amount_xof=2_000, reason="Remboursement")
    payment = _expired(order, shopper)  # 10 005 demandés, avoir de 2 000 rendu à l'expiration
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    _notify(client, payment)
    order.refresh_from_db()
    assert order.status == OS.PENDING_PAYMENT
    assert Credit.balance(shopper) == 12_005


def test_order_page_shows_what_is_left_to_pay(logged, order, shopper):
    Credit.objects.create(client=shopper, amount_xof=2_000, reason="Remboursement")
    _start(logged, order)
    assert logged.get(f"/compte/commandes/{order.number}/").context["due"] == _pending(order).amount_xof
