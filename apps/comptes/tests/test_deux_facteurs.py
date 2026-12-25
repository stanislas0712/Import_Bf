"""Double authentification (TOTP) de l'équipe dans l'administration, quand ADMIN_2FA est activé."""

import pytest
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.comptes.models import User

PASSWORD = "Mot-de-passe-solide-1"


def _code(device):
    return f"{totp(device.bin_key, device.step, device.t0, device.digits, device.drift):06d}"


@pytest.fixture(autouse=True)
def _two_factor_on(settings):
    settings.ADMIN_2FA = True


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser(
        phone="+22670555001", email="admin-2fa@example.com", password=PASSWORD
    )


def _password_login(client, user):
    response = client.post("/admin/login/", {"username": user.email, "password": PASSWORD})
    assert response.status_code == 302
    return response


def test_password_alone_does_not_open_the_admin(client, admin_user):
    _password_login(client, admin_user)
    response = client.get("/admin/catalog/product/")
    assert response.status_code == 302
    assert response.url.startswith("/admin/securite/activer/")


def test_first_login_enrolls_an_authenticator_app(client, admin_user):
    _password_login(client, admin_user)
    page = client.get("/admin/securite/activer/")
    assert page.status_code == 200
    assert "<svg" in page.content.decode()
    device = TOTPDevice.objects.get(user=admin_user, confirmed=False)
    response = client.post("/admin/securite/activer/", {"token": _code(device), "next": "/admin/"})
    assert response.status_code == 302
    device.refresh_from_db()
    assert device.confirmed
    assert client.get("/admin/catalog/product/").status_code == 200


def test_wrong_code_during_enrollment_keeps_the_admin_closed(client, admin_user):
    _password_login(client, admin_user)
    client.get("/admin/securite/activer/")
    response = client.post("/admin/securite/activer/", {"token": "000000"})
    assert "Code incorrect" in response.content.decode()
    assert not TOTPDevice.objects.filter(user=admin_user, confirmed=True).exists()
    assert client.get("/admin/").status_code == 302


def test_next_logins_ask_for_the_code(client, admin_user):
    device = TOTPDevice.objects.create(user=admin_user, name="tel", confirmed=True)
    _password_login(client, admin_user)
    assert client.get("/admin/").url.startswith("/admin/securite/verifier/")
    assert client.get("/admin/securite/activer/").url == "/admin/securite/verifier/"
    bad = client.post("/admin/securite/verifier/", {"token": "000000"})
    assert "Code incorrect" in bad.content.decode()
    # Juste après une erreur, même le bon code est refusé un moment (attente croissante).
    throttled = client.post("/admin/securite/verifier/", {"token": _code(device)})
    assert "Patientez" in throttled.content.decode()
    device.refresh_from_db()
    device.throttle_reset()  # l'attente est écoulée
    good = client.post("/admin/securite/verifier/", {"token": _code(device), "next": "/admin/"})
    assert good.status_code == 302 and good.url == "/admin/"
    assert client.get("/admin/").status_code == 200


def test_a_used_code_cannot_be_replayed(client, admin_user):
    device = TOTPDevice.objects.create(user=admin_user, name="tel", confirmed=True)
    code = _code(device)
    _password_login(client, admin_user)
    client.post("/admin/securite/verifier/", {"token": code})
    client.logout()
    _password_login(client, admin_user)
    response = client.post("/admin/securite/verifier/", {"token": code})
    assert response.status_code == 200
    assert client.get("/admin/").status_code == 302


def test_external_next_is_ignored(client, admin_user):
    device = TOTPDevice.objects.create(user=admin_user, name="tel", confirmed=True)
    _password_login(client, admin_user)
    response = client.post(
        "/admin/securite/verifier/", {"token": _code(device), "next": "https://evil.example/"}
    )
    assert response.url == "/admin/"


def test_team_session_is_short(client, admin_user, settings):
    _password_login(client, admin_user)
    assert client.session.get_expiry_age() == settings.STAFF_SESSION_SECONDS


def test_clients_are_not_affected(client, db):
    shopper = User.objects.create_user(phone="+22670555002")
    client.force_login(shopper)
    assert client.get("/").status_code == 200
    assert client.get("/admin/securite/verifier/").status_code == 302
