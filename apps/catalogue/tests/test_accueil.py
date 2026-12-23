"""Accueil : carrousel, étapes, bento et chiffres, tous tirés de la base (rien d'inventé)."""

import re
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from apps.catalogue import accueil
from apps.catalogue.services import change_status
from apps.commandes.models import Order, OrderStatusLog
from apps.comptes.models import User


@pytest.fixture(autouse=True)
def _fresh_cache():
    cache.clear()
    yield
    cache.clear()


def _publish(product):
    for status in (product.Status.IN_REVIEW, product.Status.PRICED, product.Status.PUBLISHED):
        change_status(product, status, require_photo=False)
    product.refresh_from_db()
    return product


def _delivered_order(client_user, days):
    order = Order.objects.create(
        client=client_user,
        status=Order.Status.DELIVERED,
        contact_name="Awa",
        contact_phone="+22670000099",
        subtotal_xof=10000,
        total_xof=10000,
        deposit_xof=5000,
    )
    paid = timezone.now() - timedelta(days=days + 5)
    for status, at in (
        (Order.Status.DEPOSIT_PAID, paid),
        (Order.Status.ARRIVED, paid + timedelta(days=days)),
    ):
        log = OrderStatusLog.objects.create(order=order, to_status=status)
        OrderStatusLog.objects.filter(pk=log.pk).update(created_at=at)
    return order


@pytest.mark.django_db
def test_hero_slides_come_from_real_categories(client, pricing_params, product):
    _publish(product)
    html = client.get("/").content.decode()
    slides = re.findall(r'aria-roledescription="diapositive" aria-label="(\d+) sur (\d+)"', html)
    assert slides == [("1", "2"), ("2", "2")]  # présentation + la seule catégorie fournie
    assert "Accessoires de téléphone" in html and "1 produit en ligne, dès" in html
    assert html.count("<h1") == 1  # un seul titre principal, sur la première diapositive


@pytest.mark.django_db
def test_carousel_works_without_javascript(client, pricing_params, product):
    _publish(product)
    html = client.get("/").content.decode()
    assert 'class="carousel-track"' in html  # défilement au doigt (scroll-snap)
    assert '<div class="carousel-controls" hidden>' in html  # boutons affichés par le script
    assert 'class="hero-search" action="/produits/" role="search" aria-label="Recherche rapide"' in html


@pytest.mark.django_db
def test_how_it_works_steps_are_visible_without_javascript(client, pricing_params):
    html = client.get("/").content.decode()
    assert html.count('class="how-step reveal"') == 4
    assert "Je paie l’acompte" in html and "code de remise" in html


@pytest.mark.django_db
def test_bento_lists_only_categories_with_products(client, pricing_params, product, category):
    from apps.catalogue.models import Category

    Category.objects.create(name="Vide", slug="vide")
    _publish(product)
    html = client.get("/").content.decode()
    tiles = re.findall(r'<a class="bento-tile" href="([^"]+)"', html)
    assert tiles == [f"/c/{category.slug}/"]


@pytest.mark.django_db
def test_no_figures_until_they_mean_something(client, pricing_params, product):
    _publish(product)
    assert accueil.stats() is None
    assert 'class="section stats"' not in client.get("/").content.decode()


@pytest.mark.django_db
def test_figures_are_real_once_enough_orders_were_handed_over(client, pricing_params, product, monkeypatch):
    monkeypatch.setattr(accueil, "MIN_DELIVERED", 3)
    _publish(product)
    buyer = User.objects.create_user(phone="+22670000098")
    for days in (14, 16, 18):
        _delivered_order(buyer, days)
    Order.objects.create(
        client=buyer,
        contact_name="B",
        contact_phone="+22670000097",
        subtotal_xof=1,
        total_xof=1,
        deposit_xof=1,
    )  # pas encore remise : ne compte pas
    assert accueil.stats() == {"delivered": 3, "products": 1, "delay_days": 16}
    html = client.get("/").content.decode()
    assert '<b data-count="3">3</b>' in html and "16</span> jours" in html


@pytest.mark.django_db
def test_no_review_section_without_real_reviews(client, pricing_params):
    html = client.get("/").content.decode().lower()
    assert "témoignage" not in html and "avis client" not in html
