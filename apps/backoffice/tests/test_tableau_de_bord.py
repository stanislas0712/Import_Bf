"""Tableau de bord de l'agence."""

from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission

from apps.backoffice.models import ExchangeRate
from apps.commandes.models import Order
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team

URL = "/admin/tableau-de-bord/"


def _order(client_user, status, total, deposit):
    return Order.objects.create(
        client=client_user,
        status=status,
        contact_name="A",
        contact_phone=client_user.phone,
        subtotal_xof=total,
        total_xof=total,
        deposit_xof=deposit,
    )


@pytest.fixture
def orders(db):
    shopper = User.objects.create_user(phone="+22670888001")
    _order(shopper, Order.Status.PENDING_DEPOSIT, 10_000, 6_000)  # rien d'encaissé
    _order(shopper, Order.Status.SHIPPED, 20_000, 12_000)  # acompte encaissé, solde à venir
    _order(shopper, Order.Status.ARRIVED, 30_000, 15_000)  # solde demandé
    _order(shopper, Order.Status.DELIVERED, 40_000, 20_000)  # tout encaissé
    _order(shopper, Order.Status.CANCELLED, 50_000, 25_000)  # exclue


def test_superuser_sees_amounts_orders_and_catalog(client, orders):
    ExchangeRate.objects.create(cny_to_xof=Decimal("85"))
    login_team(client, User.objects.create_superuser(phone="+22670888002", password="pw-solide-123"))
    response = client.get(URL)
    html = response.content.decode().replace(" ", " ").replace("\xa0", " ")
    assert response.status_code == 200
    assert "47 000 FCFA" in html  # acomptes : 12 000 + 15 000 + 20 000
    assert "20 000 FCFA" in html  # solde encaissé (livrée)
    assert "15 000 FCFA" in html  # solde demandé (arrivée)
    assert "8 000 FCFA" in html  # solde à venir (expédiée)
    assert "1 CNY = 85 FCFA" in html
    assert "Activité récente" in html


def test_blocks_follow_the_permissions(client, orders):
    agent = User.objects.create_user(phone="+22670888003", password="pw-solide-123", role=User.Role.MANAGER)
    agent.user_permissions.add(Permission.objects.get(codename="view_product"))
    login_team(client, agent)
    html = client.get(URL).content.decode()
    assert "Catalogue" in html
    assert "Encaissements" not in html
    assert "Activité récente" not in html


def test_dashboard_is_closed_to_clients_and_anonymous(client, db):
    assert client.get(URL).status_code == 302
    client.force_login(User.objects.create_user(phone="+22670888004"))
    response = client.get(URL)
    assert response.status_code == 302 and "/admin/login/" in response.url


def test_dashboard_requires_the_2fa_code_when_enabled(client, db, settings):
    settings.ADMIN_2FA = True
    client.force_login(User.objects.create_superuser(phone="+22670888005", password="pw-solide-123"))
    assert client.get(URL).url.startswith("/admin/securite/")


def test_admin_index_links_to_the_dashboard(client, db):
    login_team(client, User.objects.create_superuser(phone="+22670888006", password="pw-solide-123"))
    assert URL in client.get("/admin/").content.decode()
