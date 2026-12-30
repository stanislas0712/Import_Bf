"""Tableau de bord de l'agence."""

from decimal import Decimal

import pytest
from django.contrib.auth.models import Permission

from apps.backoffice.models import ExchangeRate
from apps.commandes.models import Order
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team

URL = "/admin/tableau-de-bord/"


def _order(client_user, status, total):
    return Order.objects.create(
        client=client_user,
        status=status,
        contact_name="A",
        contact_phone=client_user.phone,
        subtotal_xof=total,
        total_xof=total,
    )


@pytest.fixture
def orders(db):
    shopper = User.objects.create_user(phone="+22670888001")
    _order(shopper, Order.Status.PENDING_PAYMENT, 10_000)  # en attente de paiement
    _order(shopper, Order.Status.PROCESSING, 20_000)  # payée, pas encore livrée
    _order(shopper, Order.Status.AWAITING_DELIVERY, 30_000)  # payée, pas encore livrée
    _order(shopper, Order.Status.DELIVERED, 40_000)  # payée et livrée
    _order(shopper, Order.Status.CANCELLED, 50_000)  # exclue


def test_superuser_sees_amounts_orders_and_catalog(client, orders):
    ExchangeRate.objects.create(cny_to_xof=Decimal("85"))
    login_team(client, User.objects.create_superuser(phone="+22670888002", password="pw-solide-123"))
    response = client.get(URL)
    html = response.content.decode().replace(" ", " ").replace("\xa0", " ")
    assert response.status_code == 200
    assert "90 000 FCFA" in html  # payées : 20 000 + 30 000 + 40 000
    assert "50 000 FCFA" in html  # pas encore livrées : 20 000 + 30 000
    assert "En attente de paiement (1)" in html and "10 000 FCFA" in html
    assert "Acompte" not in html and "Solde" not in html
    assert "1 CNY = 85 FCFA" in html
    assert "Activité récente" in html


def test_blocks_follow_the_permissions(client, orders):
    agent = User.objects.create_user(phone="+22670888003", password="pw-solide-123", role=User.Role.MANAGER)
    agent.user_permissions.add(Permission.objects.get(codename="view_product"))
    login_team(client, agent)
    assert client.get(URL).status_code == 404  # version de l'administration : administrateur seul
    html = client.get("/entreprise/").content.decode()
    assert "Catalogue" in html
    assert "Encaissements" not in html
    assert "Activité récente" not in html


def test_dashboard_is_closed_to_clients_and_anonymous(client, db):
    assert client.get(URL).status_code == 302
    client.force_login(User.objects.create_user(phone="+22670888004"))
    assert client.get(URL).status_code == 404


def test_dashboard_requires_the_2fa_code_when_enabled(client, db, settings):
    settings.ADMIN_2FA = True
    client.force_login(User.objects.create_superuser(phone="+22670888005", password="pw-solide-123"))
    assert client.get(URL).url.startswith("/admin/securite/")


def test_admin_index_links_to_the_dashboard(client, db):
    login_team(client, User.objects.create_superuser(phone="+22670888006", password="pw-solide-123"))
    assert URL in client.get("/admin/").content.decode()
