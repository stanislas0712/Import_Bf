"""Pages d'erreur aux couleurs du site, sans détail technique."""

import pytest
from django.test import RequestFactory
from django.views.defaults import server_error


@pytest.mark.django_db
def test_404_page_is_friendly_and_has_no_debug_details(client, settings):
    settings.DEBUG = False
    response = client.get("/page-qui-n-existe-pas/")
    html = response.content.decode()
    assert response.status_code == 404
    assert "Page introuvable" in html
    assert "Traceback" not in html and "urlpatterns" not in html


def test_500_page_works_without_database_or_context(settings):
    settings.DEBUG = False
    response = server_error(RequestFactory().get("/"))
    html = response.content.decode()
    assert response.status_code == 500
    assert "Un problème est survenu" in html
    assert "Traceback" not in html
