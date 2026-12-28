"""Complément du lot 1 : statuts de dédouanement, remboursements et avoirs, factures du client,
e-mail à l'agence au paiement."""

# ruff: noqa: F811  (fixtures importées des tests de paiement, reprises en paramètres)

import pytest
from django.core.checks import run_checks

from apps.commandes import factures, services
from apps.commandes.models import CreditNote, Order, OrderLocked
from apps.comptes.groupes import COMMANDES
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise, login_team
from apps.paiements import alerts, providers
from apps.paiements import services as payments
from apps.paiements.models import PaymentAlert

# Lot 8 (RG-ACC-04) : chaque remboursement est validé par une seconde personne ; ces tests
# portent sur les avoirs émis, ils passent donc par la demande puis la validation.
from apps.paiements.tests.test_operations import (  # noqa: F401  (fixtures)
    anna,
    bruno,
    paid_order,
)
from apps.paiements.tests.test_operations import refund_validated as _refund
from apps.paiements.tests.test_paiements import (  # noqa: F401  (fixtures)
    _clean_cache,
    _notify,
    _pending,
    _start,
    _validate_pending,
    logged,
    order,
    shopper,
)

S = Order.Status


def _at(order, status):
    Order.objects.filter(pk=order.pk).update(status=status)
    order.refresh_from_db()
    return order


# --- Statuts et transitions -----------------------------------------------------------------


def test_no_handover_code_is_sent_at_order_level(paid_order, monkeypatch):  # noqa: F811
    """E3 / RG-LIV-01 : le dédouanement suit l'expédition (apps/expeditions) ; le code de remise
    part avec chaque livraison, plus avec le statut de la commande."""
    sent = []
    monkeypatch.setattr(
        "apps.notifications.services.send_delivery_code", lambda delivery, code: sent.append(code)
    )
    current = _at(paid_order, S.PROCESSING)
    services.change_status(current, S.AWAITING_DELIVERY)
    assert sent == []


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (S.PAID, S.COMPLETED),  # pas de raccourci jusqu'à « Terminée »
        (S.PAID, S.CANCELLED),  # une commande payée se rembourse, elle ne s'annule pas
        (S.PAID, S.AWAITING_DELIVERY),  # pas de livraison sans achat ni réception
        (S.REFUNDED, S.PAID),
    ],
)
def test_forbidden_transitions(paid_order, start, target):  # noqa: F811
    with pytest.raises(services.OrderError, match="Passage impossible"):
        services.change_status(_at(paid_order, start), target)


def test_unavailable_product_can_be_retried_or_refunded(paid_order):  # noqa: F811
    current = _at(paid_order, S.PROCESSING)
    services.change_status(current, S.UNAVAILABLE)
    services.change_status(current, S.PROCESSING)  # autre fournisseur trouvé
    services.change_status(current, S.UNAVAILABLE)
    services.change_status(current, S.REFUNDING)
    assert current.status == S.REFUNDING


def test_refunded_cannot_be_set_by_hand_in_admin(client, paid_order):  # noqa: F811
    login_team(client, User.objects.create_superuser(phone="+22670912009", password="pw-solide-123"))
    actions = {
        name for name, _ in client.get("/admin/orders/order/").context["action_form"].fields["action"].choices
    }
    # E3 : traitement, attente de livraison et remise suivent les missions, colis et codes.
    assert {"to_refunded", "to_processing", "to_awaiting_delivery", "to_delivered"}.isdisjoint(actions)
    assert "to_completed" in actions


# --- Remboursements et avoirs ----------------------------------------------------------------


def test_cancelling_a_paid_order_ends_refunded_with_a_credit_note(paid_order, anna):  # noqa: F811
    payments.cancel_and_refund(paid_order, by=anna, mode="manual", reason="Rupture", proof="OM-998877")
    _validate_pending(paid_order)
    paid_order.refresh_from_db()
    assert paid_order.status == S.REFUNDED
    assert list(paid_order.status_logs.values_list("to_status", flat=True))[-2:] == [S.REFUNDING, S.REFUNDED]
    note = paid_order.invoice.credit_notes.get()
    assert note.mode == "manual" and note.amount_xof == 12_005
    assert note.content["mode"] == "Remboursement Mobile Money"


def test_partial_refunds_keep_the_status_and_add_up_on_credit_notes(paid_order, anna):  # noqa: F811
    _refund(paid_order, anna, 2_000, key="a")
    _refund(paid_order, anna, 1_000, key="b")
    paid_order.refresh_from_db()
    assert paid_order.status == S.PAID  # remboursement partiel : la commande continue
    notes = list(paid_order.invoice.credit_notes.order_by("issued_at"))
    assert [n.amount_xof for n in notes] == [2_000, 1_000]
    assert [n.content["refunded_total"] for n in notes] == [2_000, 3_000]
    assert notes[0].number < notes[1].number


def test_credit_note_is_frozen_and_renders(paid_order, anna):  # noqa: F811
    _refund(paid_order, anna, 2_000)
    note = CreditNote.objects.get()
    note.amount_xof = 1
    with pytest.raises(OrderLocked):
        note.save()
    with pytest.raises(OrderLocked):
        note.delete()
    pdf = factures.render_credit_note_pdf(CreditNote.objects.get())
    assert pdf.startswith(b"%PDF") and len(pdf) > 1_000


def test_no_credit_note_without_an_invoice(order):  # noqa: F811
    assert factures.issue_credit_note(order, amount=1_000, mode="credit", reason="Test") is None


# --- Factures du client --------------------------------------------------------------------


def test_my_invoices_lists_invoices_and_credit_notes_of_the_client_only(
    logged,
    paid_order,
    anna,
    shopper,  # noqa: F811
):
    _refund(paid_order, anna, 2_000)
    note = CreditNote.objects.get()
    other = User.objects.create_user(phone="+22670912001")
    foreign = Order.objects.create(
        client=other, contact_name="B", contact_phone=other.phone, subtotal_xof=5, total_xof=5
    )
    factures.issue(foreign)
    html = logged.get("/compte/factures/").content.decode()
    assert paid_order.invoice.number in html and note.number in html
    assert foreign.invoice.number not in html
    assert "/compte/factures/" in logged.get("/compte/commandes/").content.decode()
    response = logged.get(f"/compte/avoirs/{note.number}.pdf")
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    assert note.number in logged.get(f"/compte/commandes/{paid_order.number}/").content.decode()


def test_another_client_cannot_download_a_credit_note(client, paid_order, anna):  # noqa: F811
    _refund(paid_order, anna, 2_000)
    note = CreditNote.objects.get()
    client.force_login(User.objects.create_user(phone="+22670912002"))
    assert client.get(f"/compte/avoirs/{note.number}.pdf").status_code == 404
    assert note.number not in client.get("/compte/factures/").content.decode()


def test_invoice_shows_the_operator_reference(paid_order):  # noqa: F811
    payment = paid_order.payments.get()
    payment.raw_response = {"check": {"data": {"operator_id": "MP2412.1234.A5678"}}}
    assert "opérateur MP2412.1234.A5678" in factures._payment_label(payment)
    payment.provider, payment.provider_reference = "manual", "Reçu 42"
    assert factures._payment_label(payment) == "Encaissement manuel · preuve Reçu 42"


# --- E-mail à l'agence ---------------------------------------------------------------------------


@pytest.fixture
def team(db):
    boss = User.objects.create_superuser(
        phone="+22670912010", password="pw-solide-123", email="chef@agence.test"
    )
    # Gestionnaire : suit les commandes, prévenu aussi.
    entreprise("+22670912011", COMMANDES, email="suivi@agence.test")
    # Client avec une adresse e-mail, membre de l'équipe sans adresse : pas destinataires.
    User.objects.create_user(phone="+22670912013", email="client@exemple.test")
    User.objects.create_user(phone="+22670912014", role=User.Role.MANAGER)
    return boss


def test_team_gets_one_email_per_paid_order_even_with_replayed_notifications(
    logged,
    order,
    team,
    mailoutbox,
    django_capture_on_commit_callbacks,  # noqa: F811
):
    _start(logged, order)
    payment = _pending(order)
    providers.SimulatedProvider.set_outcome(payment, providers.ACCEPTED)
    with django_capture_on_commit_callbacks(execute=True):
        for _ in range(3):
            _notify(logged, payment)
    # Lot 8 (cahier v2, § 8) : le client reçoit aussi « Paiement reçu », une seule fois lui aussi.
    team_mails = [m for m in mailoutbox if "chef@agence.test" in m.to]
    client_mails = [m for m in mailoutbox if m.to == [order.client.email]]
    assert len(team_mails) == 1 and len(client_mails) == 1
    assert len(mailoutbox) == 2
    mail = team_mails[0]
    assert mail.to == ["chef@agence.test", "suivi@agence.test"]
    assert order.number in mail.subject and "12 001 FCFA" in mail.subject
    assert order.client.phone not in mail.body  # numéro masqué


def test_team_is_emailed_on_a_payment_alert(team, mailoutbox, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        alerts.raise_alert(PaymentAlert.Kind.PROVIDER_DOWN, "CinetPay ne répond plus")
    assert len(mailoutbox) == 1 and "Anomalie de paiement" in mailoutbox[0].subject


def test_production_warns_without_an_email_server(settings):
    settings.IS_PRODUCTION = True
    settings.EMAIL_HOST = ""
    assert "paiements.W002" in {m.id for m in run_checks()}
    settings.EMAIL_HOST = "smtp.agence.test"
    assert "paiements.W002" not in {m.id for m in run_checks()}


def test_dashboard_lists_paid_orders_to_handle(client, paid_order):  # noqa: F811
    login_team(client, User.objects.create_superuser(phone="+22670912012", password="pw-solide-123"))
    html = client.get("/admin/tableau-de-bord/").content.decode()
    assert "Commandes payées à traiter (1)" in html and paid_order.number in html
