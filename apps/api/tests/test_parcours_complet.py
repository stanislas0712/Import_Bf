"""Lot 9, critère d'acceptation : parcours complet, de la commande à l'après-vente.

Une seule histoire, par les écrans quand le client agit et par les services quand l'équipe agit :
panier, paiement unique (agrégateur simulé : le vrai petit paiement reste à faire chez CinetPay),
mission d'achat, colis, expédition, douane, réception, remise avec le code SMS, avis,
réclamation, remboursement à deux personnes (RG-ACC-04), puis lecture par l'API.
"""

import re

from django.urls import reverse
from django.utils import timezone

from apps.catalogue.models import Product
from apps.commandes.models import CreditNote, Order
from apps.comptes.tests.outils import client_verifie, login_team
from apps.expeditions import livraisons
from apps.expeditions import services as shipments
from apps.notifications.models import Notification
from apps.paiements import operations
from apps.paiements.models import Payment
from apps.reclamations import services as claims
from apps.reclamations.models import Claim, Review

from .conftest import bought_mission, pack, pictures, ship_and_clear

OS = Order.Status


def test_full_journey_from_cart_to_after_sales(
    client, product, team, supplier, logistics, clerk, checker, sent, django_capture_on_commit_callbacks
):
    # 1. Le client commande un article à la disponibilité confirmée, et paie en une fois.
    Product.objects.filter(pk=product.pk).update(confirmed_at=timezone.now())
    awa = client_verifie("+22670777001", first_name="Awa")
    client.force_login(awa)
    client.post("/panier/ajouter/", {"product": product.reference, "quantity": 3})
    client.post(
        "/commande/", {"delivery_method": "pickup", "contact_name": "Awa", "contact_phone": "70 77 70 01"}
    )
    order = Order.objects.get(client=awa)
    assert order.status == OS.PENDING_PAYMENT and order.total_xof == 9_000
    client.post(f"/paiement/commande/{order.number}/", {"operator": "orange", "cle": "parcours-1"})
    payment = order.payments.get()
    with django_capture_on_commit_callbacks(execute=True):
        client.post(f"/paiement/simulation/{payment.reference}/", {"decision": "accept"})
    payment.refresh_from_db()
    order.refresh_from_db()
    assert payment.status == Payment.Status.SUCCEEDED and order.status == OS.PAID

    # 2. Achat en Chine : une mission, achetée et prouvée.
    mission = bought_mission(team, supplier, timezone.localdate() + timezone.timedelta(days=2))
    order.refresh_from_db()
    assert order.status == OS.PROCESSING

    # 3. Colis, expédition, douane, réception au Burkina.
    parcel = pack(supplier, mission.lines.get(), 3)
    shipment = ship_and_clear(team, [parcel])
    shipments.receive_shipment(shipment, team, received_parcels=[parcel.pk])
    order.refresh_from_db()
    assert order.status == OS.AWAITING_DELIVERY

    # 4. Remise contre le code reçu par SMS seulement.
    with django_capture_on_commit_callbacks(execute=True):
        delivery = livraisons.create_delivery(order, logistics)
    code = re.search(r"\b\d{6}\b", sent[-1][1]).group()
    livraisons.confirm(delivery, code, logistics)
    order.refresh_from_db()
    assert order.status == OS.DELIVERED

    # 5. Chaque étape est arrivée dans son espace, sans le code.
    steps = set(Notification.objects.filter(user=awa).values_list("title", flat=True))
    assert {
        "Paiement reçu",
        "Articles expédiés",
        "Arrivée au Burkina",
        "Commande prête",
        "Commande livrée",
    } <= steps
    assert not Notification.objects.filter(user=awa, body__contains=code).exists()

    # 6. Avis, puis réclamation sur une pièce abîmée.
    item = order.items.get()
    detail = reverse("orders:detail", args=[order.number])
    client.post(reverse("claims:review_new", args=[order.number, item.pk]), {"rating": "5"})
    assert Review.objects.get(order_item=item).rating == 5
    client.post(
        reverse("claims:new", args=[order.number]),
        {
            "line": item.pk,
            "kind": "damaged",
            "quantity": "1",
            "description": "Une coque est fendue.",
            "wish": "refund",
            "photos": pictures(),
        },
    )
    claim = Claim.objects.get(order_item=item)

    # 7. Remboursement : demandé par l'un, validé par un autre, plafonné à la ligne.
    claims.decide(claim, clerk, accept=True, remedy="refund", amount="3000", proof="OM-PARCOURS-1")
    claim.refresh_from_db()
    assert claim.operation.status == "requested"
    operations.approve(claim.operation, by=checker)
    claim.refresh_from_db()
    assert claim.status == Claim.Status.RESOLVED
    assert CreditNote.objects.get(invoice__order=order).amount_xof == 3_000
    assert operations.line_refundable(item) == 6_000
    assert "Remboursement effectué" in client.get(reverse("notifications:inbox")).content.decode()
    assert claim.number in client.get(detail).content.decode()

    # 8. L'API raconte la même histoire au client, et à lui seul.
    data = client.get(reverse("api:order", args=[order.number])).json()
    assert data["status"] == OS.DELIVERED and data["deliveries"][0]["delivered_at"]
    login_team(client, clerk)
    assert client.get(reverse("api:order", args=[order.number])).status_code == 404
    assert client.get(reverse("company:claim", args=[claim.number])).status_code == 200
