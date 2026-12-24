"""Audit L1 : Content-Security-Policy, aucun script externe ni en ligne."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.staticfiles import finders

from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from config.securite import build_csp

TEMPLATES = list((Path(settings.BASE_DIR) / "templates").rglob("*.html"))


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url", ["/", "/produits/", "/connexion/", "/gestionnaire/connexion/", "/admin/login/"]
)
def test_security_headers_on_every_page(client, url):
    response = client.get(url)
    csp = response["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "object-src 'none'" in csp
    assert "camera=()" in response["Permissions-Policy"]


@pytest.mark.django_db
def test_admin_pages_still_render_with_csp(client):
    login_team(client, User.objects.create_superuser(phone="+22670000123", password="Mot-de-passe-solide-1"))
    assert client.get("/admin/catalog/product/add/").status_code == 200


def test_no_inline_script_in_templates():
    """Seuls les blocs de données json_script (type application/json) sont permis."""
    offenders = []
    for path in TEMPLATES:
        for tag in re.findall(r"<script\b[^>]*>", path.read_text("utf8")):
            if "src=" not in tag:
                offenders.append(f"{path.name}: {tag}")
    assert offenders == []


def test_no_inline_event_handler_in_templates():
    pattern = re.compile(r"\son[a-z]+\s*=", re.I)
    assert [p.name for p in TEMPLATES if pattern.search(p.read_text("utf8"))] == []


def test_no_third_party_script():
    sources = [s for p in TEMPLATES for s in re.findall(r'<script[^>]+src="([^"]+)"', p.read_text("utf8"))]
    assert sources and all(s.startswith("{% static") for s in sources), sources


def test_htmx_is_served_by_the_site():
    assert finders.find("js/vendor/htmx.min.js")
    assert finders.find("js/dist/site.js")


def test_s3_media_origin_is_allowed_for_images(settings):
    settings.MEDIA_URL = "https://bucket.example.com/media/"
    assert "https://bucket.example.com" in build_csp()


def test_s3_storage_origin_is_allowed_without_media_url(settings):
    """En production, MEDIA_URL reste local : l'origine vient du stockage S3."""
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": "photos",
                "access_key": "x",
                "secret_key": "x",
                "endpoint_url": "https://s3.example.com",
                "querystring_auth": False,
            },
        },
    }
    assert "https://s3.example.com" in build_csp()
