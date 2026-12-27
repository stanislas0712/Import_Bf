"""Espace gestionnaire, version sobre : tuiles de statut, menu, stock enregistré sur place."""

import re
from pathlib import Path

from django.conf import settings

from apps.catalogue.models import Product

from .test_gestionnaire import product, sclient, supplier  # noqa: F401  (fixtures)

HTMX = {"HTTP_HX_REQUEST": "true"}
S = Product.Status


def test_manager_templates_have_no_inline_style():
    folder = Path(settings.BASE_DIR) / "templates/gestionnaire"
    assert [p.name for p in folder.glob("*.html") if 'style="' in p.read_text("utf8")] == []


def test_status_tiles_show_counts_and_the_active_filter(sclient, product):  # noqa: F811
    html = sclient.get("/gestionnaire/", {"status": S.PROPOSED}).content.decode()
    # « Toutes » + 7 statuts : le cahier v2 (§ 4, étape 6) ajoute « Retirée ».
    assert html.count('<a class="tile') == 8
    assert 'class="tile tile-proposed active" href="?status=proposed" aria-current="page"' in html
    assert "<b>1</b><span>Proposée</span>" in html


def test_menu_marks_the_current_page_and_offers_dark_mode(sclient):  # noqa: F811
    html = sclient.get("/gestionnaire/produits/import/").content.decode()
    assert 'href="/gestionnaire/produits/import/" aria-current="page"' in html
    assert 'x-data="theme"' in html and 'href="#contenu"' in html


def test_stock_saved_in_place_with_feedback(sclient, product):  # noqa: F811
    response = sclient.post(f"/gestionnaire/produits/{product.pk}/stock/", {"stock": "12"}, **HTMX)
    assert response.status_code == 200 and "Enregistré" in response.content.decode()
    product.refresh_from_db()
    assert product.stock == 12


def test_invalid_stock_explained_next_to_the_field(sclient, product):  # noqa: F811
    response = sclient.post(f"/gestionnaire/produits/{product.pk}/stock/", {"stock": "-3"}, **HTMX)
    assert response.status_code == 400
    assert '<span class="bad with-icon">' in response.content.decode()
    # htmx remplace aussi les réponses 400 : réglage dans le gabarit de base.
    html = sclient.get("/gestionnaire/").content.decode()
    assert '{"code": "400", "swap": true, "error": false}' in html


def test_product_page_stock_form_works_with_and_without_javascript(sclient, product):  # noqa: F811
    html = sclient.get(f"/gestionnaire/produits/{product.pk}/").content.decode()
    assert f'hx-post="/gestionnaire/produits/{product.pk}/stock/"' in html
    assert 'name="back"' in html  # repli sans JavaScript : retour sur la fiche


def test_product_form_fields_are_labelled_and_titles_in_order(sclient, product):  # noqa: F811
    html = sclient.get(f"/gestionnaire/produits/{product.pk}/modifier/").content.decode()
    for name in ("label_original", "price_cny", "stock"):
        inputs = re.findall(rf'<input class="field"[^>]*name="v-\d+-{name}"[^>]*>', html)
        assert inputs and all("aria-label=" in i for i in inputs)
    assert "<h3" not in html and html.count('<h2 class="section-title">') == 3


def test_old_supplier_address_redirects_to_the_manager_space(client, db):
    response = client.get("/fournisseuse/products/12/")
    assert response.status_code == 301 and response.url == "/gestionnaire/"


def test_manager_space_is_in_french_only(sclient, product):  # noqa: F811
    folder = Path(settings.BASE_DIR) / "templates/gestionnaire"
    cjk = re.compile(r"[一-鿿]")
    assert [p.name for p in folder.glob("*.html") if cjk.search(p.read_text("utf8"))] == []
    for url in ("/gestionnaire/", f"/gestionnaire/produits/{product.pk}/", "/gestionnaire/produits/nouveau/"):
        html = sclient.get(url).content.decode()
        assert '<html lang="fr">' in html and not cjk.search(html)
