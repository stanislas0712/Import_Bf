"""Lot 9 : API v1 en lecture. Droits côté serveur, refus testés (RG-ACC-03, RG-ACC-05).

Rien de ce que le client ne voit pas sur le site : prix d'achat, fournisseur, coût, calcul, code
de remise (RG-LIV-01).
"""

import json

import pytest
from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework.throttling import AnonRateThrottle

from apps.catalogue.models import Product
from apps.notifications.models import Notification

from .conftest import make_product, paid_order

HIDDEN = {
    "price_cny",
    "supplier",
    "estimated_cost_xof",
    "pricing_breakdown",
    "pricing_detail",
    "name_original",
    "hs_code",
    "code_hash",
    "margin",
}


def keys(data):
    """Toutes les clés d'une réponse JSON, à toutes les profondeurs."""
    if isinstance(data, dict):
        return set(data) | {k for v in data.values() for k in keys(v)}
    if isinstance(data, list):
        return {k for v in data for k in keys(v)}
    return set()


@pytest.fixture(autouse=True)
def slugs(db):
    """Les fiches reçoivent leur adresse à la publication ; les produits de test, ici."""

    def give():
        for p in Product.objects.filter(slug__isnull=True):
            Product.objects.filter(pk=p.pk).update(slug=f"produit-{p.pk}")

    return give


@pytest.fixture
def api():
    cache.clear()  # compteurs des limites de débit
    return APIClient()


# --- Catalogue : public, produits publiés seulement ----------------------------------------------


def test_catalog_is_public_and_hides_purchase_data(api, product, supplier, slugs):
    hidden = make_product(supplier, name="Suspendu")
    Product.objects.filter(pk=hidden.pk).update(status=Product.Status.SUSPENDED)
    slugs()
    product.refresh_from_db()
    hidden.refresh_from_db()
    response = api.get(reverse("api:products"))
    assert response.status_code == 200 and response["Content-Type"] == "application/json"
    results = response.json()["results"]
    assert [p["reference"] for p in results] == [product.reference]
    assert results[0]["price_xof"] == 3_000 and isinstance(results[0]["price_xof"], int)
    assert not keys(response.json()) & HIDDEN
    detail = api.get(reverse("api:product", args=[product.slug]))
    assert detail.status_code == 200 and not keys(detail.json()) & HIDDEN
    assert api.get(reverse("api:product", args=[hidden.slug])).status_code == 404
    assert supplier.phone not in json.dumps(detail.json())


def test_catalog_filters_by_category_and_text(api, product, supplier, slugs):
    make_product(supplier, name="Ventilateur USB")
    make_product(supplier, name="Sans adresse")  # pas encore de slug : pas dans l'API
    slugs()
    Product.objects.filter(name="Sans adresse").update(slug=None)
    by_text = api.get(reverse("api:products"), {"q": "ventilateur"}).json()["results"]
    assert [p["name"] for p in by_text] == ["Ventilateur USB"]
    by_category = api.get(reverse("api:products"), {"categorie": "accessoires"}).json()["count"]
    assert by_category == 2
    assert api.get(reverse("api:products"), {"categorie": "inconnue"}).json()["count"] == 0
    assert [c["slug"] for c in api.get(reverse("api:categories")).json()] == ["accessoires"]


def test_visitors_are_rate_limited(api, product, slugs, monkeypatch):
    slugs()
    monkeypatch.setattr(AnonRateThrottle, "THROTTLE_RATES", {"anon": "2/minute", "user": "2/minute"})
    codes = [api.get(reverse("api:products")).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


# --- Commandes : les siennes seulement -------------------------------------------------------------


def test_orders_need_a_login(api, delivered):
    assert api.get(reverse("api:orders")).status_code == 403
    assert api.get(reverse("api:order", args=[delivered.number])).status_code == 403


def test_client_follows_his_order_without_the_handover_code(api, delivered, sent):
    api.force_authenticate(delivered.client)
    (row,) = api.get(reverse("api:orders")).json()["results"]
    assert row["number"] == delivered.number and row["status"] == "delivered"
    data = api.get(reverse("api:order", args=[delivered.number])).json()
    assert [h["status"] for h in data["history"]][-1] == "delivered"
    assert data["parcels"] and data["deliveries"][0]["delivered_at"]
    assert data["items"][0]["unit_price_xof"] == 3_000
    assert not keys(data) & HIDDEN
    code = next(m for _, m in sent if "Code de remise" in m).split("Code de remise : ")[1][:6]
    assert code not in json.dumps(data)


def test_nobody_reads_the_order_of_another(api, delivered, product, supplier, clerk):
    stranger = paid_order(product, 1).client
    for user in (stranger, supplier, clerk):  # client, fournisseur, équipe : 404 par l'API
        api.force_authenticate(user)
        assert api.get(reverse("api:order", args=[delivered.number])).status_code == 404
        numbers = [o["number"] for o in api.get(reverse("api:orders")).json()["results"]]
        assert delivered.number not in numbers


# --- Messages -------------------------------------------------------------------------------------


def test_messages_are_personal_and_marked_read_by_post(api, delivered, product):
    owner = delivered.client
    note = Notification.objects.filter(user=owner).first()
    assert api.get(reverse("api:notifications")).status_code == 403
    api.force_authenticate(owner)
    listed = api.get(reverse("api:notifications")).json()
    assert listed["count"] == Notification.objects.filter(user=owner).count() > 0
    url = reverse("api:notification_read", args=[note.pk])
    assert api.get(url).status_code == 405
    assert api.post(url).json()["read"] is True
    api.force_authenticate(paid_order(product, 1).client)
    assert api.post(url).status_code == 404
    assert api.get(reverse("api:notifications")).json()["count"] == 0


def test_writes_need_the_csrf_token_of_the_session(delivered):
    owner = delivered.client
    note = Notification.objects.filter(user=owner).first()
    browser = APIClient(enforce_csrf_checks=True)
    browser.force_login(owner)
    assert browser.post(reverse("api:notification_read", args=[note.pk])).status_code == 403
    note.refresh_from_db()
    assert note.read_at is None
