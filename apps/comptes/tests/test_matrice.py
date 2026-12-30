"""Matrice des droits réglée à l'écran par l'administrateur (cahier v2, § 2 ; RG-ACC-03, RG-ACC-04)."""

import pytest
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.comptes import groupes, matrice
from apps.comptes.groupes import ADMINISTRATION, CATALOGUE, COMMANDES, COMPTABLE, DROITS, FUNCTIONS
from apps.comptes.models import OfferedRight, User
from apps.journal.models import AuditLog

from .outils import entreprise, login_team

pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    return User.objects.create_user(
        phone="+22670800001", email="admin@exemple.test", role=User.Role.ADMIN, password="x" * 12
    )


def _fresh(user):
    return User.objects.get(pk=user.pk)  # droits relus, sans le cache de has_perm


def test_starting_matrix_matches_the_code():
    table = matrice.matrix()
    assert [f["name"] for f in table["functions"]] == FUNCTIONS
    for row in table["rows"]:
        for cell in row["cells"]:
            assert cell["level"] == DROITS[cell["function"]].get(row["domain"], ""), (cell, row["domain"])


def test_a_right_removed_on_screen_does_not_come_back_after_migrate(admin):
    member = entreprise("+22670800002", CATALOGUE)
    assert member.has_perm("catalog.change_product")
    assert matrice.set_level(CATALOGUE, "fiches", groupes.L, admin)
    groupes.sync_groups()  # comme après un `migrate`
    member = _fresh(member)
    assert member.has_perm("catalog.view_product")
    assert not member.has_perm("catalog.change_product")
    assert matrice.level_of(matrice._codes(Group.objects.get(name=CATALOGUE)), "fiches") == groupes.L


def test_a_right_declared_later_is_given_once():
    group = Group.objects.get(name=CATALOGUE)
    right = OfferedRight.objects.filter(group=group, permission__codename="change_product").get()
    group.permissions.remove(right.permission)
    right.delete()  # comme un droit que le code déclare pour la première fois
    groupes.sync_groups()
    assert group.permissions.filter(codename="change_product").exists()
    assert OfferedRight.objects.filter(group=group, permission__codename="change_product").count() == 1


def test_each_change_is_written_to_the_audit_log(admin):
    matrice.set_level(COMPTABLE, "fiches", groupes.L, admin)
    entry = AuditLog.objects.get(action=AuditLog.Action.GROUP_RIGHTS)
    assert entry.actor == admin
    assert entry.changes == {"Fiches et propositions": ["Aucun accès", "Lecture"]}
    assert entry.note == "Comptable : Fiches et propositions"


def test_nothing_changes_when_the_level_is_the_same(admin):
    assert not matrice.set_level(CATALOGUE, "fiches", groupes.E, admin)
    assert not AuditLog.objects.filter(action=AuditLog.Action.GROUP_RIGHTS).exists()


def test_only_the_administrator_sets_the_matrix():
    member = entreprise("+22670800003", ADMINISTRATION)
    with pytest.raises(matrice.MatrixError):
        matrice.set_level(CATALOGUE, "fiches", groupes.L, member)
    assert _fresh(entreprise("+22670800004", CATALOGUE)).has_perm("catalog.change_product")


def test_request_and_validation_levels_exist_only_for_refunds(admin):
    """RG-ACC-04 : « Demande » et « Validation » séparent qui demande et qui valide un remboursement."""
    with pytest.raises(matrice.MatrixError):
        matrice.set_level(CATALOGUE, "fiches", groupes.DEMANDE, admin)
    matrice.set_level(COMMANDES, "remboursements", groupes.V, admin)
    member = _fresh(entreprise("+22670800005", COMMANDES))
    assert member.has_perm("payments.peut_valider_remboursement")
    assert not member.has_perm("payments.peut_rembourser")


def test_a_right_added_by_hand_shows_as_custom(admin):
    group = Group.objects.get(name=CATALOGUE)
    group.permissions.add(*groupes.permission_objects({"orders.view_order"}))
    row = next(r for r in matrice.matrix()["rows"] if r["domain"] == "commandes")
    cell = next(c for c in row["cells"] if c["function"] == CATALOGUE)
    assert cell["level"] == matrice.CUSTOM


# --- Écran ----------------------------------------------------------------------------------------


def test_administrator_sets_a_level_on_screen(client, admin):
    login_team(client, admin)
    page = client.get(reverse("company:functions"))
    assert page.status_code == 200
    assert "Matrice des droits" in page.content.decode()
    field = f"{FUNCTIONS.index(CATALOGUE)}-fiches"
    response = client.post(reverse("company:functions"), {field: groupes.L}, follow=True)
    assert "Droits modifiés : Catalogue · Fiches et propositions." in response.content.decode()
    assert not _fresh(entreprise("+22670800006", CATALOGUE)).has_perm("catalog.change_product")


def test_custom_cell_left_as_is_is_not_touched(client, admin):
    group = Group.objects.get(name=CATALOGUE)
    group.permissions.add(*groupes.permission_objects({"orders.view_order"}))
    login_team(client, admin)
    field = f"{FUNCTIONS.index(CATALOGUE)}-commandes"
    client.post(reverse("company:functions"), {field: matrice.CUSTOM})
    assert group.permissions.filter(codename="view_order").exists()
    assert not AuditLog.objects.filter(action=AuditLog.Action.GROUP_RIGHTS).exists()


def test_team_member_with_every_function_cannot_open_the_matrix(client):
    login_team(client, entreprise("+22670800007", *FUNCTIONS))
    assert client.get(reverse("company:functions")).status_code == 404
    field = f"{FUNCTIONS.index(CATALOGUE)}-fiches"
    assert client.post(reverse("company:functions"), {field: groupes.L}).status_code == 404
    assert _fresh(entreprise("+22670800008", CATALOGUE)).has_perm("catalog.change_product")


def test_menu_shows_the_matrix_to_the_administrator_only(client, admin):
    login_team(client, admin)
    assert reverse("company:functions") in client.get(reverse("company:dashboard")).content.decode()
    client.logout()
    login_team(client, entreprise("+22670800009", ADMINISTRATION))
    assert reverse("company:functions") not in client.get(reverse("company:dashboard")).content.decode()
