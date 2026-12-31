"""Page « Finaliser la commande » : montants, zone et boutons cohérents avec ce que le client choisit."""

from django.utils import timezone

from apps.commandes.models import Order
from apps.comptes.models import User

from .test_devis import _second_product, _stale
from .test_storefront import product  # noqa: F401  (fixture)
from .test_zones import CHECKOUT, _cart, _zones


def test_no_zone_is_chosen_for_the_client(client, product):  # noqa: F811
    """Plusieurs zones : sans choix, la commande est refusée au lieu de facturer la première."""
    _zones()
    _cart(client, product)
    assert "Choisissez votre zone" in client.get("/commande/").content.decode()
    response = client.post("/commande/", {**CHECKOUT, "delivery_method": "home", "delivery_zone": ""})
    assert "Choisissez votre zone de livraison." in response.content.decode()
    assert response.context["amounts"]["total"] is None and not Order.objects.exists()


def test_mixed_cart_shows_one_amount_per_choice(client, product):  # noqa: F811
    """RG-DEV-05 : chaque bouton a son propre total (devis pour tout, ou articles disponibles)."""
    near, _ = _zones()
    other = _second_product(product)
    _stale(product)
    _cart(client, product)
    client.post("/panier/ajouter/", {"product": other.reference, "quantity": 3})
    context = client.get("/commande/").context
    everything = context["cart_subtotal"]
    assert context["subtotal"] < everything
    assert context["amounts_by_method"][f"zone:{near.pk}"] == {
        "fee": 1_500,
        "total": context["subtotal"] + 1_500,
        "quote_total": everything + 1_500,
    }


def test_quote_only_cart_does_not_talk_about_paying_now(client, product):  # noqa: F811
    _stale(product)
    _cart(client, product)
    main = client.get("/commande/").content.decode().split("<main")[1].split("</main>")[0]
    assert "Total estimé" in main and "vous ne payez rien maintenant" in main
    assert "Orange Money" not in main


def test_buttons_are_disabled_until_the_order_is_possible(client, product):  # noqa: F811
    _cart(client, product)
    assert client.get("/commande/").context["blocked"] is False
    User.objects.update(email_verified_at=None)
    page = client.get("/commande/")
    assert page.context["blocked"] and 'value="commander" disabled' in page.content.decode()
    User.objects.update(email_verified_at=timezone.now())
    type(product).objects.filter(pk=product.pk).update(min_order_qty=50)
    assert client.get("/commande/").context["blocked"]
    assert "Passer la commande" not in client.get("/panier/").content.decode()
