"""Catégories dans l'espace entreprise : création, rangement et droits."""

import pytest
from django.urls import reverse

from apps.catalogue.models import Category
from apps.comptes.groupes import CATALOGUE, COMMANDES, COMPTABLE
from apps.comptes.tests.outils import entreprise, login_team
from apps.journal.models import AuditLog

pytestmark = pytest.mark.django_db
LIST = "/entreprise/categories/"
NEW = "/entreprise/categories/nouvelle/"


@pytest.fixture
def editor(client):
    user = entreprise("+22670444001", CATALOGUE)
    login_team(client, user)
    return user


def test_the_catalogue_team_creates_a_category_and_its_child(client, editor):
    assert client.post(NEW, {"name": "Téléphones", "position": 1, "is_active": "on"}).url == LIST
    phones = Category.objects.get(slug="telephones")
    client.post(NEW, {"name": "Coques", "parent": phones.pk, "position": 0, "is_active": "on"})
    html = client.get(LIST).content.decode()
    assert Category.objects.get(name="Coques").parent == phones
    assert html.index("Téléphones") < html.index("Coques")
    assert AuditLog.objects.filter(actor=editor, note="Catégorie créée").count() == 2


def test_renaming_keeps_the_public_address(client, editor):
    category = Category.objects.create(name="Mode", slug="mode")
    client.post(reverse("company:category", args=[category.pk]), {"name": "Mode femme", "position": 3})
    category.refresh_from_db()
    assert (category.name, category.slug, category.position, category.is_active) == (
        "Mode femme",
        "mode",
        3,
        False,
    )


def test_same_name_and_third_level_are_refused(client, editor):
    top = Category.objects.create(name="Maison", slug="maison")
    child = Category.objects.create(name="Cuisine", slug="cuisine", parent=top)
    other = Category.objects.create(name="Jardin", slug="jardin")
    assert "porte déjà ce nom" in client.post(NEW, {"name": "maison", "position": 0}).content.decode()
    assert client.post(NEW, {"name": "Poêles", "parent": child.pk, "position": 0}).status_code == 200
    page = reverse("company:category", args=[top.pk])
    response = client.post(page, {"name": "Maison", "parent": other.pk, "position": 0})
    assert "doit rester principale" in response.content.decode()
    client.post(NEW, {"name": "Maison", "parent": other.pk, "position": 0})  # même nom, autre rayon
    assert Category.objects.get(name="Maison", parent=other).slug == "maison-2"


def test_reading_and_writing_follow_the_function(client):
    category = Category.objects.create(name="Mode", slug="mode")
    page = reverse("company:category", args=[category.pk])
    login_team(client, entreprise("+22670444002", COMMANDES))  # lecture seule
    html = client.get(LIST).content.decode()
    assert "Mode" in html and "Nouvelle catégorie" not in html and page not in html
    assert client.get(page).status_code == client.post(NEW, {"name": "X"}).status_code == 403
    login_team(client, entreprise("+22670444003", COMPTABLE))
    assert client.get(LIST).status_code == 403
