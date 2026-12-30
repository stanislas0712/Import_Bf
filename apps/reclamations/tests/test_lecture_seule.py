"""En lecture seule, l'espace entreprise ne montre aucun bouton d'action (cahier v2, § 2).

Le serveur refuse déjà l'action (403, voir apps/comptes/tests/test_acces_vues.py) ; ici on
vérifie que l'écran ne la propose pas. Le test parcourt l'espace à partir du tableau de bord, lien
après lien, avec un compte qui a le droit de tout voir et de ne rien modifier.
"""

import re

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.comptes import groupes
from apps.comptes.tests.outils import entreprise, login_team
from apps.reclamations import services as claims

from .conftest import pictures

pytestmark = pytest.mark.django_db

FORM = re.compile(r"<form\b[^>]*>", re.I)
LINK = re.compile(r'href="(/entreprise/[^"#]*)"')
# Formulaires POST admis en lecture seule : la déconnexion.
ALLOWED_ACTIONS = ("/compte/deconnexion/", "/connexion/deconnexion/", "/deconnexion/")
MAX_PAGES = 120


@pytest.fixture
def reader():
    """Compte « entreprise » qui voit tout ce que la matrice permet de voir, et ne modifie rien."""
    codes = set()
    for domain in groupes.DOMAINS:
        if domain != "utilisateurs":
            codes |= groupes.level_permissions(domain, groupes.L)
    group = Group.objects.create(name="Lecture seule (test)")
    group.permissions.add(*groupes.permission_objects(codes))
    return entreprise("+22670810001", "Lecture seule (test)")


def _post_forms(html):
    found = []
    for tag in FORM.findall(html):
        if re.search(r'method="post"', tag, re.I):
            action = re.search(r'action="([^"]*)"', tag)
            action = action.group(1) if action else ""
            if not action.endswith(ALLOWED_ACTIONS):
                found.append(tag)
    return found


def test_read_only_member_sees_no_action_button(client, reader, item):
    claims.open_claim(
        item.order.client,
        item,
        kind="damaged",
        quantity=1,
        description="Écran fêlé",
        wish="refund",
        photos=pictures(),
    )
    login_team(client, reader)
    todo, seen, leaks = [reverse("company:dashboard")], set(), {}
    while todo and len(seen) < MAX_PAGES:
        url = todo.pop(0)
        if url in seen:
            continue
        seen.add(url)
        response = client.get(url)
        if response.status_code != 200 or "text/html" not in response.get("Content-Type", ""):
            continue
        html = response.content.decode()
        forms = _post_forms(html)
        if forms:
            leaks[url] = forms
        for link in LINK.findall(html):
            path = link.split("?")[0]
            if path not in seen and not path.endswith((".pdf", ".csv", ".xlsx")):
                todo.append(path)
    assert len(seen) > 15, sorted(seen)  # le parcours a bien atteint les pages de détail
    assert not leaks, leaks
