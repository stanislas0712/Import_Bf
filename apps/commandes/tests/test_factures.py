"""Paiement unique : facture émise au paiement, numérotée sans trou, figée, réservée au client."""

import pytest
from django.utils import timezone

from apps.commandes import factures, services
from apps.commandes.models import Invoice, InvoiceCounter, Order, OrderLocked
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from apps.paiements.tests.test_paiements import (  # noqa: F401  (fixtures)
    _clean_cache,
    logged,
    order,
    paid_order,
    shopper,
)

S = Order.Status


def _new_order(client_user, total=5_000):
    return Order.objects.create(
        client=client_user,
        contact_name="Awa",
        contact_phone=client_user.phone,
        subtotal_xof=total,
        total_xof=total,
    )


# --- Émission -----------------------------------------------------------------------


def test_invoice_is_issued_when_the_order_is_paid(paid_order):  # noqa: F811
    invoice = paid_order.invoice
    year = timezone.now().year
    assert invoice.number == f"FA-{year}-000001"
    assert invoice.total_xof == paid_order.total_xof
    content = invoice.content
    assert content["order"]["number"] == paid_order.number
    assert content["total"] == paid_order.total_xof
    assert [row["amount"] for row in content["paid_with"]] == [12_005]


def test_invoice_numbers_follow_each_other_without_gaps(shopper):  # noqa: F811
    numbers = [factures.issue(_new_order(shopper)).number for _ in range(3)]
    year = timezone.now().year
    assert numbers == [f"FA-{year}-{n:06d}" for n in (1, 2, 3)]
    assert InvoiceCounter.objects.get(year=year).last == 3


def test_issuing_twice_returns_the_same_invoice(shopper):  # noqa: F811
    fresh = _new_order(shopper)
    assert factures.issue(fresh) == factures.issue(fresh)
    assert Invoice.objects.count() == 1


def test_no_invoice_before_payment(order):  # noqa: F811
    assert not Invoice.objects.filter(order=order).exists()


def test_invoice_can_never_be_changed_or_deleted(paid_order):  # noqa: F811
    invoice = paid_order.invoice
    invoice.total_xof = 1
    with pytest.raises(OrderLocked):
        invoice.save()
    with pytest.raises(OrderLocked):
        invoice.delete()
    invoice.refresh_from_db()
    assert invoice.total_xof == paid_order.total_xof


def test_pdf_is_generated_from_the_frozen_copy(paid_order):  # noqa: F811
    pdf = factures.render_pdf(paid_order.invoice)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1_000
    # Une modification du compte client ne change pas la facture déjà émise.
    paid_order.client.first_name = "Nouveau"
    paid_order.client.save()
    assert paid_order.invoice.content["client"]["name"] != "Nouveau"


# --- Téléchargement ----------------------------------------------------------------------


def test_client_downloads_the_invoice_of_a_paid_order(logged, paid_order):  # noqa: F811
    html = logged.get(f"/compte/commandes/{paid_order.number}/").content.decode()
    assert f"/compte/commandes/{paid_order.number}/facture.pdf" in html
    response = logged.get(f"/compte/commandes/{paid_order.number}/facture.pdf")
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    assert paid_order.invoice.number in response["Content-Disposition"]
    assert "no-store" in response["Cache-Control"]
    assert b"".join(response).startswith(b"%PDF")


def test_no_invoice_link_before_payment(logged, order):  # noqa: F811
    assert "facture.pdf" not in logged.get(f"/compte/commandes/{order.number}/").content.decode()
    assert logged.get(f"/compte/commandes/{order.number}/facture.pdf").status_code == 404


def test_another_client_cannot_download_the_invoice(client, paid_order):  # noqa: F811
    client.force_login(User.objects.create_user(phone="+22670900077"))
    assert client.get(f"/compte/commandes/{paid_order.number}/facture.pdf").status_code == 404
    client.logout()
    response = client.get(f"/compte/commandes/{paid_order.number}/facture.pdf")
    assert response.status_code == 302  # connexion demandée


def test_invoices_are_read_only_in_admin(client, paid_order):  # noqa: F811
    login_team(client, User.objects.create_superuser(phone="+22670900078", password="pw-solide-123"))
    invoice = paid_order.invoice
    assert invoice.number in client.get("/admin/orders/invoice/").content.decode()
    response = client.get(f"/admin/orders/invoice/{invoice.pk}/pdf/")
    assert response.status_code == 200 and response["Content-Type"] == "application/pdf"
    assert client.get("/admin/orders/invoice/add/").status_code == 403
    assert client.post(f"/admin/orders/invoice/{invoice.pk}/delete/").status_code == 403


# --- Cycle de vie et réglages ---------------------------------------------------------


def test_lifecycle_follows_the_specification(shopper):  # noqa: F811
    current = _new_order(shopper)
    for status in (
        S.PAID,
        S.PURCHASE_PENDING,
        S.PURCHASE_CONFIRMED,
        S.PREPARING,
        S.SHIPPED,
        S.IN_TRANSIT,
        S.ARRIVED,
        S.IN_CUSTOMS,
        S.CLEARED,
        S.AWAITING_DELIVERY,
        S.OUT_FOR_DELIVERY,
    ):
        services.change_status(current, status)
    assert current.status == S.OUT_FOR_DELIVERY
    with pytest.raises(services.OrderError, match="code de remise"):
        services.change_status(current, S.DELIVERED)


@pytest.mark.parametrize(
    ("start", "target"),
    [
        (S.PENDING_PAYMENT, S.SHIPPED),  # pas d'expédition sans paiement
        (S.PURCHASE_CONFIRMED, S.CANCELLED),  # achat fait : remboursement, pas d'annulation simple
        (S.SHIPPED, S.PAID),  # pas de retour en arrière
        (S.CANCELLED, S.PENDING_PAYMENT),
    ],
)
def test_forbidden_transitions(shopper, start, target):  # noqa: F811
    current = _new_order(shopper)
    Order.objects.filter(pk=current.pk).update(status=start)
    with pytest.raises(services.OrderError, match="Passage impossible"):
        services.change_status(current, target)


def test_every_status_has_an_icon():
    from apps.catalogue.templatetags.store import ORDER_STATUS_ICONS, ORDER_STEP_ICONS

    assert set(ORDER_STATUS_ICONS) == set(S.values)
    assert set(ORDER_STEP_ICONS) == set(services.TIMELINE)


def test_delivery_fee_must_be_a_multiple_of_5(db):
    """Les frais de livraison sont désormais réglés par zone (RG-PRX-07) et non plus par le
    réglage DELIVERY_FEE_XOF : le contrôle de démarrage paiements.E008 est remplacé par une
    contrainte en base. La règle est la même : multiple de 5, total payé = total affiché."""
    from django.db import IntegrityError, transaction

    from apps.backoffice.models import DeliveryZone

    with pytest.raises(IntegrityError), transaction.atomic():
        DeliveryZone.objects.create(name="Bobo-Dioulasso", fee_xof=1_502)
    assert DeliveryZone.objects.create(name="Bobo-Dioulasso", fee_xof=1_500).fee_xof == 1_500
