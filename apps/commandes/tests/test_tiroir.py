"""Panier latéral : contenu chargé par htmx, mise à jour sur place, repli sans JavaScript."""

import re

from apps.commandes import services

from .test_storefront import product  # noqa: F401  (fixture)

HTMX = {"HTTP_HX_REQUEST": "true"}


def _add(client, item, quantity=2):
    client.post("/panier/ajouter/", {"product": item.reference, "quantity": quantity})


def test_drawer_lists_lines_total_and_deposit(client, product):  # noqa: F811
    _add(client, product, 10)
    response = client.get("/panier/apercu/", **HTMX)
    html = response.content.decode()
    line = response.context["lines"][0]
    assert product.name in html and "10 articles" in html
    assert services.compute_deposit([line], line.line_total_xof) == response.context["deposit"]
    assert 'href="/commande/"' in html and 'href="/panier/"' in html
    assert "<html" not in html  # fragment seul


def test_empty_drawer(client, db):
    html = client.get("/panier/apercu/").content.decode()
    assert "Votre panier est vide" in html and "Passer la commande" not in html


def test_drawer_is_private(client, db):
    assert "no-store" in client.get("/panier/apercu/")["Cache-Control"]


def test_drawer_quantity_buttons_update_in_place(client, product):  # noqa: F811
    _add(client, product, 3)
    key = client.session["cart"].popitem()[0]
    response = client.post(f"/panier/{key}/", {"quantity": 4, "from": "tiroir"}, **HTMX)
    html = response.content.decode()
    assert response.status_code == 200 and "4 articles" in html
    assert 'hx-swap-oob="outerHTML:.cart-badge"' in html and ">4</span>" in html  # compteur de l'en-tête
    response = client.post(f"/panier/{key}/", {"quantity": 0, "from": "tiroir"}, **HTMX)
    assert "Votre panier est vide" in response.content.decode()


def test_cart_update_without_javascript_still_redirects(client, product):  # noqa: F811
    _add(client, product, 3)
    key = client.session["cart"].popitem()[0]
    response = client.post(f"/panier/{key}/", {"quantity": 5})
    assert response.status_code == 302 and response["Location"] == "/panier/"


def test_cart_links_work_without_javascript(client, product):  # noqa: F811
    html = client.get("/").content.decode()
    links = re.findall(r"<a [^>]*data-cart-link[^>]*>", html)
    assert len(links) == 2 and all('href="/panier/"' in a and 'x-on:click.prevent="open"' in a for a in links)
    assert '<dialog class="drawer" id="tiroir-panier"' in html and 'data-url="/panier/apercu/"' in html
    assert 'id="annonce" role="status" aria-live="polite"' in html


def test_add_to_cart_with_htmx_triggers_the_animation_event(client, product):  # noqa: F811
    response = client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2}, **HTMX)
    assert response["HX-Trigger"] == "cart-added"
