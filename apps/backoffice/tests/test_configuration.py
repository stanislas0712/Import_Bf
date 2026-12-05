"""Tests de configuration de sécurité (fichiers d'infrastructure et réglages)."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings

COMPOSE = Path(settings.BASE_DIR) / "docker-compose.yml"


def test_docker_services_only_listen_on_localhost():
    """Audit H2 : Redis/PostgreSQL/MinIO de dev ne doivent pas être joignables depuis le réseau."""
    ports = re.findall(r'^\s*-\s*"([^"]+)"\s*$', COMPOSE.read_text("utf8"), flags=re.M)
    published = [p for p in ports if re.fullmatch(r"[\d.:]+", p)]
    assert published, "aucun port trouvé dans docker-compose.yml"
    assert all(p.startswith("127.0.0.1:") for p in published), published


# --- Audit M1 : réglages sûrs par défaut -------------------------------------------


@pytest.mark.parametrize("entry_point", ["config/wsgi.py", "config/asgi.py"])
def test_web_entry_points_default_to_production(entry_point):
    source = (Path(settings.BASE_DIR) / entry_point).read_text("utf8")
    assert 'setdefault("DJANGO_SETTINGS_MODULE", "config.reglages.prod")' in source


def _load_dev_settings(allowed_hosts):
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "config.reglages.dev",
        "DJANGO_ALLOWED_HOSTS": allowed_hosts,
    }
    return subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        cwd=settings.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
    )


def test_dev_settings_refuse_a_public_domain():
    result = _load_dev_settings("boutique.example.bf,localhost")
    assert result.returncode != 0
    assert "config.reglages.prod" in result.stderr


def test_dev_settings_accept_local_network_addresses():
    result = _load_dev_settings("localhost,127.0.0.1,192.168.1.20")
    assert result.returncode == 0, result.stderr


def test_production_never_shows_the_sms_code():
    source = (Path(settings.BASE_DIR) / "config/reglages/prod.py").read_text("utf8")
    assert "OTP_SHOW_CODE = False" in source
    assert "DEBUG = False" in source
