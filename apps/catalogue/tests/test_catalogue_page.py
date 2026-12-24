"""Page catalogue : badges des cartes, filtres htmx (résultats + formulaire hors bande), sans JS."""

import pytest

from apps.catalogue.models import Product
from apps.catalogue.views import FAST_DAYS, LOW_STOCK_ORDERS

from .test_vitrine_filtres import _make

HTMX = {"HTTP_HX_REQUEST": "true"}


@pytest.mark.django_db
def test_badges_fast_delivery_and_low_stock(client, pricing_params, supplier, category):
    fast = _make(supplier, category, "Rapide", 20, days=FAST_DAYS)
    slow = _make(supplier, category, "Lent", 20, days=FAST_DAYS + 10)
    Product.objects.filter(pk=fast.pk).update(stock=LOW_STOCK_ORDERS * 2 - 1, min_order_qty=2)
    html = client.get("/produits/").content.decode()
    assert html.count("Arrivée rapide</span>") == 1
    assert html.count("Stock limité</span>") == 1
    assert slow.name in html


@pytest.mark.django_db
def test_undeclared_stock_is_not_low(client, pricing_params, supplier, category):
    product = _make(supplier, category, "Sans stock déclaré", 20)
    Product.objects.filter(pk=product.pk).update(stock=0)
    assert "Stock limité" not in client.get("/produits/").content.decode()


@pytest.mark.django_db
def test_htmx_filter_returns_results_and_form_out_of_band(client, pricing_params, supplier, category):
    _make(supplier, category, "Casque", 20)
    response = client.get("/produits/", {"prix_min": 100, "revendeur": 1}, **HTMX)
    html = response.content.decode()
    assert "<html" not in html
    assert 'id="results"' in html
    assert 'id="filtres-form" method="get" hx-swap-oob="true"' in html
    assert '<span class="badge-count">2</span>' in html  # deux filtres actifs
    assert "HX-Request" in response["Vary"]


@pytest.mark.django_db
def test_history_restore_gets_the_full_page(client, pricing_params, supplier, category):
    _make(supplier, category, "Casque", 20)
    html = client.get("/produits/", HTTP_HX_REQUEST="true", HTTP_HX_HISTORY_RESTORE_REQUEST="true").content
    assert b"<html" in html and b'id="filtres"' in html
    assert b"hx-swap-oob" not in html


@pytest.mark.django_db
def test_page_works_without_javascript(client, pricing_params, supplier, category):
    _make(supplier, category, "Casque", 20)
    html = client.get("/produits/").content.decode()
    # Formulaire classique (GET + bouton) et liens de tri et de pages ordinaires.
    assert (
        'id="filtres-form" method="get"' in html
        and '<button class="btn btn-primary btn-block" type="submit">' in html
    )
    assert "hx-swap-oob" not in html
    assert 'href="?tri=prix-asc"' in html or "tri=prix-asc" in html
    assert "js/dist/catalogue.js" in html


@pytest.mark.django_db
def test_product_links_are_real_links_not_htmx(client, pricing_params, supplier, category):
    """Un lien vers une fiche ne doit pas hériter du chargement htmx des résultats : la page
    produit entière (en-tête, pied) s'insérait sinon dans la colonne des résultats."""
    from html.parser import HTMLParser

    class Boosted(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack, self.boosted_cards, self.boosted_navs = [], 0, set()

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            boost = attrs.get("hx-boost")
            inherited = self.stack[-1] if self.stack else False
            on = inherited if boost is None else boost == "true"
            if tag == "a" and "product-card" in (attrs.get("class") or "") and on:
                self.boosted_cards += 1
            if tag == "nav" and on:
                self.boosted_navs.add(attrs.get("class"))
            if tag not in ("img", "input", "br", "meta", "link", "source", "hr", "use", "path"):
                self.stack.append(on)

        def handle_endtag(self, tag):
            if (
                tag not in ("img", "input", "br", "meta", "link", "source", "hr", "use", "path")
                and self.stack
            ):
                self.stack.pop()

    _make(supplier, category, "Fiche de test", 20)
    html = client.get("/produits/").content.decode()
    parser = Boosted()
    parser.feed(html)
    assert "product-card" in html and parser.boosted_cards == 0
    assert "sorts" in parser.boosted_navs
