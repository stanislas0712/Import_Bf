"""Audit M2 : connexions par mot de passe (administration, espace gestionnaire)."""

import importlib

import pytest
from django.urls import clear_url_caches

from apps.comptes.confidentialite import axes_client_str, mask_login, mask_phone
from apps.comptes.models import User

PASSWORD = "Mot-de-passe-solide-1"


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser(phone="+22670444444", email="admin@example.com", password=PASSWORD)


def _fail(client, url, phone, times=5):
    for _ in range(times):
        client.post(url, {"username": phone, "password": "mauvais"})


def test_admin_login_is_locked_after_5_failures(client, admin_user):
    _fail(client, "/admin/login/", admin_user.email)
    response = client.post("/admin/login/", {"username": admin_user.email, "password": PASSWORD})
    assert response.status_code == 429
    assert "Trop de tentatives" in response.content.decode()
    assert "_auth_user_id" not in client.session


def test_lockout_targets_account_and_address_not_the_account_everywhere(client, admin_user):
    _fail(client, "/admin/login/", admin_user.email)
    response = client.post(
        "/admin/login/",
        {"username": admin_user.email, "password": PASSWORD},
        REMOTE_ADDR="198.51.100.20",
    )
    assert response.status_code == 302
    assert client.session["_auth_user_id"] == str(admin_user.pk)


def test_old_manager_login_page_logs_nobody_in(client, admin_user):
    """Cahier v2, § 2 : une seule page de connexion. L'ancienne page du gestionnaire (téléphone +
    mot de passe) renvoie vers elle sans rien vérifier : elle ne révèle plus aucun mot de passe."""
    response = client.post("/gestionnaire/connexion/", {"username": admin_user.phone, "password": PASSWORD})
    assert response.status_code == 302 and response.url.startswith("/connexion/")
    assert "_auth_user_id" not in client.session


def test_admin_address_comes_from_settings(settings, client, admin_user):
    import config.urls

    settings.ADMIN_URL = "gestion-x7k2/"
    try:
        importlib.reload(config.urls)
        clear_url_caches()
        assert client.get("/admin/login/").status_code == 404
        response = client.get("/gestion-x7k2/login/")
        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
    finally:
        settings.ADMIN_URL = "admin/"
        importlib.reload(config.urls)
        clear_url_caches()


def test_lockout_logs_never_contain_the_full_number():
    assert mask_phone("+8613800000009") == "+86 •• •• •• 09"
    text = axes_client_str("+22670123456", "203.0.113.5", "UA", "/admin/login/", None)
    assert "70123456" not in text and "56" in text
    assert mask_login("Stanis.Admin@example.com") == "S•••@example.com"
    assert "Stanis.Admin" not in axes_client_str("Stanis.Admin@example.com", "203.0.113.5", "UA", "/", None)
