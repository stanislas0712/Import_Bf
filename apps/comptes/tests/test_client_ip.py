import pytest
from django.core.cache import cache
from django.test import RequestFactory

from apps.comptes.models import User
from apps.comptes.net import client_ip


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def _request(remote="10.0.0.2", forwarded=None):
    extra = {"REMOTE_ADDR": remote}
    if forwarded is not None:
        extra["HTTP_X_FORWARDED_FOR"] = forwarded
    return RequestFactory().get("/", **extra)


def test_without_proxy_uses_remote_addr(settings):
    settings.NUM_PROXIES = 0
    assert client_ip(_request(forwarded="1.1.1.1")) == "10.0.0.2"


def test_behind_nginx_uses_address_added_by_nginx(settings):
    settings.NUM_PROXIES = 1
    assert client_ip(_request(forwarded="41.203.1.7")) == "41.203.1.7"


def test_spoofed_entries_are_ignored(settings):
    """Le visiteur peut inventer des entrées à gauche ; seule celle de Nginx compte."""
    settings.NUM_PROXIES = 1
    assert client_ip(_request(forwarded="9.9.9.9, 41.203.1.7")) == "41.203.1.7"


def test_missing_header_falls_back_to_remote_addr(settings):
    settings.NUM_PROXIES = 1
    assert client_ip(_request()) == "10.0.0.2"


@pytest.mark.django_db
def test_otp_limit_is_per_visitor_behind_nginx(client, settings):
    """Avant la correction, le 4e visiteur derrière Nginx était bloqué (même REMOTE_ADDR pour tous)."""
    settings.NUM_PROXIES = 1
    for i in range(5):
        User.objects.create_user(phone=f"+2267000000{i}")
        response = client.post(
            "/connexion/sms/",
            {"phone": f"7000000{i}"},
            REMOTE_ADDR="172.18.0.5",  # le conteneur Nginx
            HTTP_X_FORWARDED_FOR=f"41.203.1.{i}",
        )
        assert response.status_code == 302, f"visiteur {i} bloqué"


@pytest.mark.django_db
def test_otp_limit_still_applies_to_one_visitor(client, settings):
    settings.NUM_PROXIES = 1
    for i in range(4):
        User.objects.create_user(phone=f"+2267100000{i}")
    statuses = [
        client.post(
            "/connexion/sms/",
            {"phone": f"7100000{i}"},
            REMOTE_ADDR="172.18.0.5",
            HTTP_X_FORWARDED_FOR="41.203.1.99",
        ).status_code
        for i in range(4)
    ]
    assert statuses == [302, 302, 302, 200]
