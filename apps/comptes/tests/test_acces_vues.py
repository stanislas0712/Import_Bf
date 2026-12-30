"""Aucune adresse des espaces n'échappe à un contrôle d'accès côté serveur (RG-ACC-05).

Le test parcourt toutes les routes des espaces entreprise, fournisseur et gestionnaire, et non
une liste écrite à la main : une vue ajoutée demain sans décorateur d'accès le fait échouer.
"""

import pytest
from django.urls import URLPattern, URLResolver, get_resolver, reverse

from apps.comptes.models import User

from .outils import entreprise, login_team

pytestmark = pytest.mark.django_db

# Espace → contrôles admis. Les routes publiques sont listées à part, avec leur raison.
EXPECTED = {
    "company": {"company", "admin"},
    "supplier": {"supplier"},
    "manager": {"manager"},
}
PUBLIC = {
    "manager:login": "ancienne page de connexion : redirige vers la connexion commune",
    "manager:logout": "déconnexion, ouverte à tous comme celle du site",
}
DUMMY = {"int": 999999, "str": "X-INCONNU", "slug": "inconnu", "path": "inconnu"}


def _routes():
    found = []

    def walk(patterns, namespace, prefix_converters):
        for pattern in patterns:
            converters = {**prefix_converters, **pattern.pattern.converters}
            if isinstance(pattern, URLResolver):
                walk(pattern.url_patterns, pattern.namespace or namespace, converters)
            elif isinstance(pattern, URLPattern) and namespace in EXPECTED and pattern.name:
                kinds = {name: type(conv).__name__ for name, conv in converters.items()}
                found.append((f"{namespace}:{pattern.name}", pattern.callback, kinds))

    walk(get_resolver().url_patterns, None, {})
    return found


ROUTES = _routes()
GUARDED = [(name, view, kinds) for name, view, kinds in ROUTES if name not in PUBLIC]


def _url(name, kinds):
    kwargs = {}
    for arg, converter in kinds.items():
        key = converter.removesuffix("Converter").lower()
        kwargs[arg] = DUMMY.get(key, "inconnu")
    return reverse(name, kwargs=kwargs)


def _statuses(client, url):
    return {client.get(url).status_code, client.post(url).status_code}


def test_routes_are_found():
    names = {name for name, _view, _kinds in ROUTES}
    assert {"company:dashboard", "company:users", "supplier:home", "manager:dashboard"} <= names
    assert len(GUARDED) > 60


@pytest.mark.parametrize(("name", "view", "kinds"), GUARDED, ids=[r[0] for r in GUARDED])
def test_every_view_has_an_access_check(name, view, kinds):
    access = getattr(view, "access", None)
    assert access is not None, f"{name} : aucun décorateur d'accès (company_required, admin_required…)"
    assert access[0] in EXPECTED[name.split(":")[0]], f"{name} : contrôle {access[0]!r} inattendu ici"


@pytest.mark.parametrize(("name", "view", "kinds"), GUARDED, ids=[r[0] for r in GUARDED])
def test_anonymous_visitor_is_sent_to_login(client, name, view, kinds):
    url = _url(name, kinds)
    for response in (client.get(url), client.post(url)):
        assert response.status_code in (302, 405), name
        if response.status_code == 302:
            assert "connexion" in response["Location"] or "login" in response["Location"], name


@pytest.mark.parametrize(("name", "view", "kinds"), GUARDED, ids=[r[0] for r in GUARDED])
def test_client_never_enters_a_space(client, name, view, kinds):
    client.force_login(User.objects.create_user(phone="+22670900001"))
    statuses = _statuses(client, _url(name, kinds))
    refused = 403 if name.startswith("manager:") else 404
    assert statuses <= {refused, 405} and statuses != {405}, (name, statuses)


@pytest.mark.parametrize(
    ("name", "view", "kinds"),
    [r for r in GUARDED if not r[0].startswith("supplier:")],
    ids=[r[0] for r in GUARDED if not r[0].startswith("supplier:")],
)
def test_supplier_never_enters_the_company_space(client, name, view, kinds):
    client.force_login(User.objects.create_user(phone="+22670900002", role=User.Role.SUPPLIER))
    statuses = _statuses(client, _url(name, kinds))
    refused = 403 if name.startswith("manager:") else 404
    assert statuses <= {refused, 405} and statuses != {405}, (name, statuses)


@pytest.mark.parametrize(
    ("name", "view", "kinds"),
    [r for r in GUARDED if r[0].startswith(("company:", "supplier:"))],
    ids=[r[0] for r in GUARDED if r[0].startswith(("company:", "supplier:"))],
)
def test_team_member_without_function_gets_nothing(client, name, view, kinds):
    """Sans fonction : 403 là où un droit est exigé, 404 chez le fournisseur et l'administrateur."""
    login_team(client, entreprise("+22670900003"))
    kind, perm = view.access
    if kind == "company" and perm is None:
        pytest.skip("page ouverte à toute l'équipe (tableau de bord)")
    statuses = _statuses(client, _url(name, kinds))
    refused = 403 if kind == "company" else 404
    assert statuses <= {refused, 405} and statuses != {405}, (name, statuses)


def test_company_pages_without_a_named_right_are_listed():
    """Seul le tableau de bord est ouvert à toute l'équipe ; il n'affiche que ce que chacun peut voir."""
    open_pages = sorted(name for name, view, _k in GUARDED if view.access == ("company", None))
    assert open_pages == ["company:dashboard"]
