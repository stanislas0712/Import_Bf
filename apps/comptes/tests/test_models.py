import pytest

from apps.comptes.models import User
from apps.comptes.tests.outils import login_team


@pytest.mark.django_db
def test_client_created_without_password_cannot_log_in_with_password():
    user = User.objects.create_user(phone="+22670000001")
    assert user.role == User.Role.CLIENT
    assert not user.has_usable_password()


@pytest.mark.django_db
def test_superuser_is_admin():
    admin = User.objects.create_superuser(phone="+22670000002", password="s3cret-pass")
    assert admin.role == User.Role.ADMIN
    assert admin.is_staff and admin.is_superuser
    assert admin.is_agency_staff


@pytest.mark.django_db
def test_healthcheck(client):
    response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.django_db
def test_admin_user_pages_render(client):
    admin = User.objects.create_superuser(phone="+22670000003", password="s3cret-pass")
    login_team(client, admin)
    assert client.get("/admin/accounts/user/add/").status_code == 200
    assert client.get(f"/admin/accounts/user/{admin.pk}/change/").status_code == 200
