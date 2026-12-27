"""Lot 4 à la caisse : livraison selon la zone (RG-PRX-07), articles à confirmer signalés dès le
panier (RG-DEV-05)."""

from datetime import timedelta

from django.utils import timezone

from apps.backoffice.models import DeliveryZone
from apps.catalogue.models import Product
from apps.commandes.models import Order
from apps.comptes.tests.outils import client_verifie

from .test_storefront import product  # noqa: F401  (fixture)

CHECKOUT = {"contact_name": "Awa", "contact_phone": "+22670000010", "address": "Secteur 15, près du marché"}


def _zones():
    DeliveryZone.objects.all().delete()
    return (
        DeliveryZone.objects.create(name="Ouagadougou", fee_xof=1_500, position=0),
        DeliveryZone.objects.create(name="Ouaga 2000", fee_xof=2_500, position=1),
    )


def _cart(client, item, qty=2):
    client.force_login(client_verifie("+22670000123"))
    client.post("/panier/ajouter/", {"product": item.reference, "quantity": qty})


def test_home_delivery_charges_the_fee_of_the_chosen_zone(client, product):  # noqa: F811
    """RG-PRX-07 : la livraison s'ajoute avant le paiement, selon la zone ; copiée dans la commande."""
    _, far = _zones()
    _cart(client, product)
    page = client.get("/commande/").content.decode()
    assert "Ouaga 2000 · 2 500 FCFA" in page and "à partir de 1 500 FCFA" in page
    client.post("/commande/", {**CHECKOUT, "delivery_method": "home", "delivery_zone": far.pk})
    order = Order.objects.get()
    assert (order.delivery_zone, order.delivery_zone_name, order.delivery_fee_xof) == (
        far,
        "Ouaga 2000",
        2_500,
    )
    assert order.total_xof == order.subtotal_xof + 2_500


def test_pickup_is_free_and_has_no_zone(client, product):  # noqa: F811
    _zones()
    _cart(client, product)
    client.post("/commande/", {**CHECKOUT, "delivery_method": "pickup"})
    order = Order.objects.get()
    assert (order.delivery_zone, order.delivery_fee_xof) == (None, 0)


def test_inactive_zone_cannot_be_forced(client, product):  # noqa: F811
    near, far = _zones()
    far.is_active = False
    far.save()
    _cart(client, product)
    assert "Ouaga 2000" not in client.get("/commande/").content.decode()
    client.post("/commande/", {**CHECKOUT, "delivery_method": "home", "delivery_zone": far.pk})
    assert Order.objects.get().delivery_zone == near  # zone inconnue : la première proposée


def test_without_any_zone_home_delivery_is_not_offered(client, product):  # noqa: F811
    DeliveryZone.objects.all().delete()
    _cart(client, product)
    assert 'value="home"' not in client.get("/commande/").content.decode()
    client.post("/commande/", {**CHECKOUT, "delivery_method": "home"})
    order = Order.objects.get()
    assert (order.delivery_method, order.delivery_fee_xof) == ("pickup", 0)


def test_cart_flags_the_lines_to_confirm(client, product):  # noqa: F811
    """RG-DEV-05 : le client sait dès le panier qu'un article passera par un devis."""
    _cart(client, product)
    assert "À confirmer par le fournisseur" not in client.get("/panier/").content.decode()
    Product.objects.filter(pk=product.pk).update(confirmed_at=timezone.now() - timedelta(days=8))
    assert "À confirmer par le fournisseur" in client.get("/panier/").content.decode()
