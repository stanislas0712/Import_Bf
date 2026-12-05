"""Audit H1 : un code SMS ne doit jamais ouvrir un compte de l'équipe ou de la fournisseuse."""

import pytest
from django.core.cache import cache

from apps.comptes.models import User
from apps.comptes.otp import request_otp


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


def _login_with_sms(client, phone):
    code = request_otp(phone)
    session = client.session
    session["otp_phone"] = phone
    session["otp_next"] = "/"
    session.save()
    return client.post("/connexion/code/", {"code": code})


@pytest.mark.django_db
@pytest.mark.parametrize(
    "attrs",
    [
        {"role": User.Role.ADMIN, "is_staff": True, "is_superuser": True},
        {"role": User.Role.CATALOG_AGENT, "is_staff": True},
        {"role": User.Role.LOGISTICS},
        {"role": User.Role.SUPPLIER},
        {"role": User.Role.CLIENT, "is_staff": True},
    ],
)
def test_sms_code_never_opens_a_privileged_account(client, attrs):
    User.objects.create_user(phone="+22670555555", password="Mot-de-passe-solide-1", **attrs)
    response = _login_with_sms(client, "+22670555555")
    assert response.status_code == 200
    assert "Code incorrect." in response.content.decode()
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_sms_code_still_logs_a_client_in(client):
    User.objects.create_user(phone="+22670666666")
    response = _login_with_sms(client, "+22670666666")
    assert response.status_code == 302
    assert client.session["_auth_user_id"]


@pytest.mark.django_db
def test_new_number_becomes_a_client(client):
    _login_with_sms(client, "+22670777777")
    assert User.objects.get(phone="+22670777777").role == User.Role.CLIENT


@pytest.mark.django_db
def test_sms_code_hidden_when_display_disabled_even_with_debug(client, settings):
    """Audit M1 : DEBUG seul ne suffit plus à afficher le code à l'écran."""
    settings.DEBUG = True
    settings.OTP_SHOW_CODE = False
    response = client.post("/connexion/", {"phone": "70888888"}, follow=True)
    assert "votre code est" not in response.content.decode()


@pytest.mark.django_db
def test_sms_code_shown_in_local_development(client, settings):
    settings.OTP_SHOW_CODE = True
    response = client.post("/connexion/", {"phone": "70999999"}, follow=True)
    assert "votre code est" in response.content.decode()
