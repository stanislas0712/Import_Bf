"""Références publiques : pas d'identifiant de base dans les pages ni dans les URL."""

import re

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.catalogue.models import Product, ProductImage
from apps.catalogue.services import change_status
from apps.catalogue.tests.outils import code_sh_de_test

S = Product.Status


def _publish(product):
    ProductImage.objects.create(product=product, image=SimpleUploadedFile("a.jpg", b"x"))
    for status in (S.IN_REVIEW, S.PRICED, S.PUBLISHED):
        change_status(product, status)
    product.refresh_from_db()
    return product


@pytest.mark.django_db
def test_reference_is_random_and_unambiguous(product):
    assert re.fullmatch(r"IF-[2-9A-HJKMNP-Z]{6}", product.reference)
    assert str(product.pk) not in product.reference


@pytest.mark.django_db
def test_page_shows_reference_not_id(client, pricing_params, product):
    product = _publish(product)
    html = client.get(f"/p/{product.slug}/").content.decode()
    assert f"Réf. {product.reference}" in html
    assert f"Réf. {product.pk}<" not in html
    assert f'name="product" value="{product.reference}"' in html


@pytest.mark.django_db
def test_same_name_gets_reference_suffix_not_id(pricing_params, supplier, category, product):
    first = _publish(product)
    twin = Product.objects.create(
        hs_code=code_sh_de_test(),
        supplier=supplier,
        name_original="Case",
        name=first.name,
        price_cny=10,
        weight_kg=0.2,
        length_cm=10,
        width_cm=8,
        height_cm=2,
        stock=10,
        category=category,
    )
    twin = _publish(twin)
    assert first.slug == "coque-de-telephone"
    assert twin.slug == f"coque-de-telephone-{twin.reference.lower()}"


@pytest.mark.django_db
def test_old_url_redirects_permanently(client, pricing_params, product):
    product = _publish(product)
    Product.objects.filter(pk=product.pk).update(legacy_slug=f"coque-de-telephone-{product.pk}")
    response = client.get(f"/p/coque-de-telephone-{product.pk}/")
    assert response.status_code == 301
    assert response["Location"] == f"/p/{product.slug}/"


@pytest.mark.django_db
def test_unknown_or_unpublished_old_url_is_404(client, pricing_params, product):
    product = _publish(product)
    Product.objects.filter(pk=product.pk).update(legacy_slug="ancien")
    change_status(product, S.SUSPENDED)
    assert client.get("/p/ancien/").status_code == 404
    assert client.get("/p/inconnu/").status_code == 404


@pytest.mark.django_db
def test_cart_refuses_raw_ids(client, pricing_params, product):
    product = _publish(product)
    assert client.post("/panier/ajouter/", {"product": product.pk, "quantity": 2}).status_code == 404
    assert (
        client.post(
            "/panier/ajouter/", {"product": product.reference, "variant": "x", "quantity": 2}
        ).status_code
        == 404
    )
    assert client.post("/panier/ajouter/", {"product": product.reference, "quantity": 2}).status_code == 302
