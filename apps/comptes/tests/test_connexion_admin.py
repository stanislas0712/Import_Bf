"""Administration : connexion par e-mail + mot de passe, sans code d'application par défaut."""

import pytest
from django.core.exceptions import ValidationError

from apps.comptes.forms import TEAM_EMAIL_REQUIRED, UserChangeAdminForm
from apps.comptes.groupes import COMMANDES
from apps.comptes.models import User
from apps.comptes.tests.outils import entreprise

PASSWORD = "Mot-de-passe-solide-1"
R = User.Role


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser(phone="+22670888001", email="Admin@Example.com", password=PASSWORD)


def _login(client, username, password=PASSWORD):
    return client.post("/admin/login/", {"username": username, "password": password})


def test_two_factor_is_off_by_default(settings):
    assert settings.ADMIN_2FA is False


def test_email_and_password_open_the_admin_without_a_code(client, admin_user):
    response = _login(client, "admin@example.com")  # majuscules ignorées
    assert response.status_code == 302
    assert client.get("/admin/").status_code == 200
    assert client.get("/admin/payments/payment/").status_code == 200


def test_login_page_asks_for_an_email(client, db):
    html = client.get("/admin/login/").content.decode()
    # Page du thème Jazzmin : champ texte libellé « E-mail » ; le formulaire exige une adresse valide.
    assert 'placeholder="E-mail"' in html


def test_phone_is_no_longer_accepted_in_the_admin(client, admin_user):
    response = _login(client, admin_user.phone)
    assert response.status_code == 200 and "_auth_user_id" not in client.session


def test_wrong_password_is_refused_with_a_neutral_message(client, admin_user):
    response = _login(client, "admin@example.com", "mauvais")
    assert "E-mail ou mot de passe incorrect" in response.content.decode()
    assert "_auth_user_id" not in client.session


def test_a_manager_never_opens_the_admin(client, db):
    """L'administration est réservée à l'administrateur ; l'équipe passe par la connexion commune."""
    entreprise("+22670888002", COMMANDES, email="gest@example.com", password=PASSWORD)
    _login(client, "gest@example.com")
    assert "_auth_user_id" not in client.session
    response = client.post("/connexion/", {"username": "gest@example.com", "password": PASSWORD})
    assert response.url == "/entreprise/"
    assert client.get("/admin/orders/order/").status_code == 404


def test_a_client_email_never_opens_the_admin(client, db):
    User.objects.create_user(phone="+22670888003", email="client@example.com", password=PASSWORD)
    _login(client, "client@example.com")
    assert "_auth_user_id" not in client.session


def test_two_factor_pages_are_skipped_when_off(client, admin_user):
    _login(client, "admin@example.com")
    assert client.get("/admin/securite/activer/").url == "/admin/"
    assert client.get("/admin/securite/verifier/").url == "/admin/"


def test_two_factor_can_be_switched_back_on(client, admin_user, settings):
    settings.ADMIN_2FA = True
    _login(client, "admin@example.com")
    assert client.get("/admin/").url.startswith("/admin/securite/activer/")


def test_email_is_unique_whatever_the_case(admin_user):
    other = User(phone="+22670888004", email="ADMIN@example.com", role=R.MANAGER)
    with pytest.raises(ValidationError, match="déjà utilisé"):
        other.validate_constraints()
    # Plusieurs comptes sans e-mail restent possibles (clients).
    User.objects.create_user(phone="+22670888005")
    User.objects.create_user(phone="+22670888006")


def test_team_accounts_need_an_email(admin_user):
    form = UserChangeAdminForm(
        instance=admin_user,
        data={"phone": admin_user.phone, "email": "", "role": R.MANAGER, "date_joined": "2026-01-01 00:00"},
    )
    assert not form.is_valid() and TEAM_EMAIL_REQUIRED in form.errors["email"]
