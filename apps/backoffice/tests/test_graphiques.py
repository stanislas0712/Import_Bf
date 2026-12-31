"""Graphiques du tableau de bord : périodes, montants et cloisonnement par droit."""

import json
import re
from datetime import date, timedelta

import pytest
from django.contrib.auth.models import Group, Permission
from django.urls import reverse
from django.utils import timezone

from apps.backoffice.graphiques import Window, figures
from apps.commandes.models import Order
from apps.comptes.groupes import CATALOGUE, COMMANDES
from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from apps.paiements.models import LedgerEntry


def _order(shopper, total, days_ago=0, status=Order.Status.PAID):
    order = Order.objects.create(
        client=shopper,
        status=status,
        contact_name="A",
        contact_phone="70000000",
        subtotal_xof=total,
        total_xof=total,
    )
    Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
    return order


def _collect(order, amount, kind=LedgerEntry.Kind.COLLECTION):
    return LedgerEntry.objects.create(order=order, kind=kind, amount_xof=amount)


def _kpi(data, code):
    return next((k for k in data["kpis"] if k["code"] == code), None)


@pytest.fixture
def boss(db):
    return User.objects.create_superuser(phone="+22670888020", password="pw-solide-123")


@pytest.fixture
def shopper(db):
    return User.objects.create_user(phone="+22670888021")


def _manager(*groups, phone="+22670888022"):
    user = User.objects.create_user(phone=phone, password="pw-solide-123", role=User.Role.MANAGER)
    user.groups.set(Group.objects.filter(name__in=groups))
    return user


@pytest.mark.parametrize(("code", "count"), [("7", 7), ("30", 30), ("90", 13), ("365", 12), ("abc", 30)])
def test_each_period_has_its_buckets(code, count):
    window = Window(code, date(2026, 12, 28))
    assert len(window.starts) == len(window.labels) == len(window.titles) == count
    assert window.previous[1] < window.start


def test_series_put_each_day_in_its_bucket():
    window = Window("365", date(2026, 3, 15))
    assert window.start == date(2025, 4, 1) and window.previous == (date(2024, 4, 1), date(2025, 3, 15))
    series = window.series({date(2025, 4, 30): 5, date(2025, 5, 1): 7, date(2025, 3, 31): 99})
    assert series[:2] == [5, 7] and sum(series) == 12
    weeks = Window("90", date(2026, 12, 28))
    assert weeks.series({date(2026, 12, 28): 1, date(2026, 12, 21): 1})[-2:] == [1, 1]
    assert Window("365", date(2028, 2, 29)).previous[1] == date(2027, 2, 28)


def test_amounts_match_the_orders_and_the_ledger(boss, shopper):
    order = _order(shopper, 30_000)
    _order(shopper, 10_000, days_ago=2)
    _order(shopper, 20_000, days_ago=9)  # période précédente
    _order(shopper, 99_000, status=Order.Status.CANCELLED)
    _collect(order, 30_000)
    _collect(order, 5_000, LedgerEntry.Kind.CASH)
    _collect(order, -2_000, LedgerEntry.Kind.REFUND)
    data = figures(boss, "7")
    text = json.dumps(data, ensure_ascii=False).replace("\u202f", " ").replace("\xa0", " ")
    assert data["orders"] == [0, 0, 0, 0, 1, 0, 1]
    assert _kpi(data, "orders")["text"] == "2" and _kpi(data, "orders")["change"] == "+100 %"
    assert data["flows"][0]["values"][-1] == 35_000
    assert '"35 000 FCFA"' in text and "dont 2 000 FCFA remboursés" in text
    assert '"20 000 FCFA"' in text  # panier moyen : (30 000 + 10 000) / 2


def test_amounts_are_only_sent_to_those_who_may_read_them(shopper):
    order = _order(shopper, 30_000)
    _collect(order, 30_000)
    seller = figures(_manager(COMMANDES), "30")
    assert [k["code"] for k in seller["kpis"]] == ["orders"]
    assert "flows" not in seller and "operators" not in seller and seller["top"]["amount"] == []
    assert "FCFA" not in json.dumps(seller)
    assert figures(_manager(CATALOGUE, phone="+22670888023"), "30")["kpis"] == []


def test_page_and_json_show_the_same_figures(client, boss, shopper):
    _collect(_order(shopper, 30_000), 30_000)
    login_team(client, boss)
    url = reverse("company:dashboard")
    html = client.get(url, {"periode": "90"}).content.decode()
    embedded = json.loads(re.search(r'id="tableau-donnees"[^>]*>(.*?)</script>', html, re.S).group(1))
    response = client.get(url, {"periode": "90", "format": "json"})
    assert response["Content-Type"] == "application/json" and response.json() == embedded
    assert re.search(r'data-periode="90" aria-current="true"', html)


def test_json_follows_the_access_rules(client, shopper):
    url = reverse("company:dashboard") + "?format=json"
    assert client.get(url).status_code == 302
    client.force_login(shopper)
    assert client.get(url).status_code == 404


def test_a_manager_without_function_sees_no_chart(client, db):
    agent = _manager(phone="+22670888024")
    agent.user_permissions.add(Permission.objects.get(codename="view_product"))
    login_team(client, agent)
    html = client.get(reverse("company:dashboard")).content.decode()
    assert "tableau-donnees" not in html and "Fiches publiées" in html


def test_dates_stay_in_french_whatever_the_browser_says(client, boss):
    login_team(client, boss)
    response = client.get(
        reverse("company:dashboard"), {"periode": "365", "format": "json"}, headers={"Accept-Language": "en"}
    )
    months = {title.split()[0] for title in response.json()["titles"]}
    assert "janvier" in {m.lower() for m in months}
