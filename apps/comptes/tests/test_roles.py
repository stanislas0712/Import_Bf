"""Quatre rôles (cahier v2, § 2) : client, fournisseur, entreprise, administrateur. Les accès
découlent du rôle ; les droits de l'entreprise, de ses fonctions (groupes Django)."""

import importlib

import pytest
from django.apps import apps as django_apps

from apps.comptes.groupes import CATALOGUE, COMMANDES
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise, login_team

R = User.Role


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("role", "staff", "superuser"),
    [(R.CLIENT, False, False), (R.SUPPLIER, False, False), (R.MANAGER, True, False), (R.ADMIN, True, True)],
)
def test_access_follows_the_role(role, staff, superuser):
    user = User.objects.create_user(phone="+22670977001", role=role, is_staff=True, is_superuser=True)
    user.refresh_from_db()
    assert (user.is_staff, user.is_superuser) == (staff, superuser)


@pytest.mark.django_db
def test_demoting_an_admin_removes_every_right():
    user = User.objects.create_superuser(phone="+22670977002", password="pw-solide-123")
    user.role = R.CLIENT
    user.save(update_fields=["role"])
    user.refresh_from_db()
    assert not user.is_staff and not user.is_superuser


@pytest.mark.django_db
def test_manager_rights():
    """Fonction « Commandes » : suit les commandes et voit les livraisons ; ni argent, ni journal, ni fiches.

    Lot 6 (matrice du cahier v2, logistique en lecture) : la remise au client revient à la Logistique.
    Lot 8 (matrice, ligne « Remboursements » : « Demande ») : elle demande un remboursement, sans
    jamais le valider (RG-ACC-04).
    """
    manager = entreprise("+22670977003", COMMANDES)
    assert manager.has_perm("orders.view_order") and manager.has_perm("shipments.view_delivery")
    assert manager.has_perm("payments.peut_rembourser")
    for perm in (
        "orders.peut_remettre",
        "shipments.change_delivery",
        "payments.view_payment",
        "payments.peut_valider_remboursement",
        "audit.view_auditlog",
        "catalog.change_product",
    ):
        assert not manager.has_perm(perm), perm
    manager.is_active = False
    assert not manager.has_perm("orders.view_order")


@pytest.mark.django_db
def test_manager_in_the_admin_sees_orders_not_money(client):
    login_team(client, entreprise("+22670977004", COMMANDES))
    assert client.get("/admin/orders/order/").status_code == 200
    actions = {
        name for name, _ in client.get("/admin/orders/order/").context["action_form"].fields["action"].choices
    }
    # E3 (lot 6) : les étapes logistiques passent par les expéditions ; il reste « Terminée ».
    # Lot 8 : « Annuler et rembourser » crée une demande (matrice « Demande »), validée par une autre
    # personne ; la liste des demandes est visible, l'action de validation ne l'est pas (RG-ACC-04).
    assert "to_completed" in actions and "cancel_and_refund" in actions
    assert client.get("/admin/payments/payment/").status_code == 403
    page = client.get("/admin/payments/manualoperation/")
    assert page.status_code == 200
    form = page.context["action_form"]  # None : aucune action permise
    assert form is None or "approve" not in {name for name, _ in form.fields["action"].choices}
    assert client.get("/admin/accounts/user/").status_code == 403
    html = client.get("/admin/tableau-de-bord/").content.decode()
    assert "Commandes par statut" in html
    assert "Encaissements" not in html and "Alertes de paiement" not in html


@pytest.mark.django_db
def test_admin_sees_payments_and_can_settle(client):
    admin = User.objects.create_superuser(phone="+22670977005", password="pw-solide-123")
    login_team(client, admin)
    assert client.get("/admin/payments/payment/").status_code == 200
    assert client.get("/admin/payments/manualoperation/add/").status_code == 200
    html = client.get("/admin/tableau-de-bord/").content.decode()
    assert "Encaissements" in html and "Alertes de paiement" in html


@pytest.mark.django_db
def test_manager_uses_the_product_space(client):
    """Fonction « Catalogue » : connexion par e-mail, puis l'espace de saisie des fiches."""
    entreprise("+8613800000077", CATALOGUE, password="pw-12345678", email="fiches@agence.test")
    response = client.post(
        "/connexion/", {"username": "fiches@agence.test", "password": "pw-12345678", "next": "/gestionnaire/"}
    )
    assert response.status_code == 302 and client.get("/gestionnaire/").status_code == 200


@pytest.mark.django_db
def test_old_roles_become_three():
    migration = importlib.import_module("apps.comptes.migrations.0005_trois_roles")
    make = User.objects.create_user
    old = {
        "supplier": make(phone="+22670977010"),
        "catalog_agent": make(phone="+22670977011"),
        "logistics": make(phone="+22670977012"),
    }
    for role, user in old.items():
        User.objects.filter(pk=user.pk).update(role=role, is_staff=role != "supplier")
    boss = make(phone="+22670977013")
    User.objects.filter(pk=boss.pk).update(is_staff=True, is_superuser=True)
    staff_client = make(phone="+22670977014")
    User.objects.filter(pk=staff_client.pk).update(is_staff=True)
    migration.to_three_roles(django_apps, None)
    roles = dict(User.objects.values_list("phone", "role"))
    assert {roles[u.phone] for u in old.values()} == {"manager"}
    assert roles[boss.phone] == "admin" and roles[staff_client.phone] == "manager"
    assert User.objects.get(pk=old["supplier"].pk).is_staff
