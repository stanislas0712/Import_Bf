"""Fiche produit : encadré de confiance (délai, acompte / solde exacts), palier suivant."""

from datetime import timedelta

import pytest
from django.utils import timezone
from django.utils.formats import date_format

from apps.catalogue.formats import fcfa
from apps.catalogue.models import Product
from apps.commandes.cart import CartLine
from apps.commandes.services import compute_deposit, quote

from .test_vitrine_filtres import _make


@pytest.mark.django_db
def test_quote_matches_the_cart(pricing_params, supplier, category):
    p = _make(supplier, category, "Coque", 20, [(10, "0.10")], moq=2)
    line = CartLine(key="", product=p, variant=None, quantity=12)
    q = quote(p, None, 12)
    assert q["total"] == line.line_total_xof
    assert q["deposit"] == compute_deposit([line], line.line_total_xof)
    assert q["deposit"] + q["balance"] == q["total"]


@pytest.mark.django_db
def test_product_page_shows_arrival_dates_and_split(client, pricing_params, supplier, category):
    p = _make(supplier, category, "Coque", 20, moq=2, days=23)
    Product.objects.filter(pk=p.pk).update(estimated_days_min=15)
    html = client.get(f"/p/{p.slug}/").content.decode()
    today = timezone.localdate()
    assert date_format(today + timedelta(days=23), "j F") in html
    q = quote(p, None, 2)
    assert fcfa(q["deposit"]) in html and fcfa(q["balance"]) in html
    assert 'hx-params="product,variant,quantity"' in html  # pas de jeton CSRF dans l'adresse


@pytest.mark.django_db
def test_deposit_preview_follows_quantity(client, pricing_params, supplier, category):
    p = _make(supplier, category, "Coque", 20, [(10, "0.10")], moq=2)
    html = client.get("/panier/acompte/", {"product": p.reference, "quantity": 12}).content.decode()
    q = quote(p, None, 12)
    assert fcfa(q["deposit"]) in html and fcfa(q["balance"]) in html
    assert "Pour 12 pièces" in html


@pytest.mark.django_db
def test_deposit_preview_clamps_quantity_and_ignores_bad_variant(client, pricing_params, supplier, category):
    p = _make(supplier, category, "Coque", 20, moq=3)
    html = client.get(
        "/panier/acompte/", {"product": p.reference, "quantity": -5, "variant": "abc"}
    ).content.decode()
    assert "Pour 3 pièces" in html
    big = client.get("/panier/acompte/", {"product": p.reference, "quantity": 10**9}).content.decode()
    assert "Pour 10000 pièces" in big


@pytest.mark.django_db
def test_deposit_preview_hides_unpublished_products(client, pricing_params, supplier, category):
    p = _make(supplier, category, "Coque", 20)
    Product.objects.filter(pk=p.pk).update(status=Product.Status.SUSPENDED)
    assert client.get("/panier/acompte/", {"product": p.reference}).status_code == 404


@pytest.mark.django_db
def test_next_tier_hint_is_ready_for_javascript(client, pricing_params, supplier, category):
    with_tiers = _make(supplier, category, "Coque", 20, [(10, "0.10")])
    without = _make(supplier, category, "Câble", 20)
    assert 'id="tier-next"' in client.get(f"/p/{with_tiers.slug}/").content.decode()
    assert 'id="tier-next"' not in client.get(f"/p/{without.slug}/").content.decode()
