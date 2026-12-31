"""Présentation commune des espaces : menu, chiffres du haut de page, recherche et pagination."""

import pytest

from apps.comptes.models import User
from apps.sourcing.models import ProductProposal

pytestmark = pytest.mark.django_db
P = ProductProposal.Status


def _user(role, email, phone):
    return User.objects.create_user(phone=phone, password="motdepasse-long", email=email, role=role)


def _propose(supplier, name, status=P.PROPOSED):
    return ProductProposal.objects.create(
        supplier=supplier,
        name=name,
        status=status,
        price_cny="10",
        weight_kg="0.2",
        length_cm="10",
        width_cm="10",
        height_cm="5",
    )


@pytest.fixture
def mei(client):
    user = _user(User.Role.SUPPLIER, "mei@example.test", "+22670000081")
    client.force_login(user)
    return user


def test_supplier_tiles_only_count_own_proposals(client, mei):
    other = _user(User.Role.SUPPLIER, "autre@example.test", "+22670000082")
    _propose(mei, "Coque")
    _propose(mei, "Câble", P.NEEDS_INFO)
    for i in range(3):
        _propose(other, f"Autre {i}")
    tiles = {t["label"]: t["value"] for t in client.get("/fournisseur/propositions/").context["tuiles"]}
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert tiles == {
        "Proposed products": 2,
        "Awaiting review": 1,
        "More information requested": 1,
        "Product pages created": 0,
    }


def test_supplier_list_is_searchable_and_paginated(client, mei):
    for i in range(31):
        _propose(mei, f"Coque {i}")
    _propose(mei, "Montre")
    html = client.get("/fournisseur/propositions/?q=coque").content.decode()
    # Espace fournisseur en anglais (cahier v2, § 10).
    assert "Montre" not in html and "1–30 of 31" in html
    assert 'href="?q=coque&amp;page=2"' in html  # la recherche est conservée d'une page à l'autre
    assert "31–31 of 31" in client.get("/fournisseur/propositions/?q=coque&page=2").content.decode()


def test_menu_marks_the_current_page(client, mei):
    html = client.get("/fournisseur/confirmations/").content.decode()
    assert html.count('href="/fournisseur/confirmations/" aria-current="page"') == 1
    assert 'x-data="theme"' in html and 'href="#contenu"' in html
