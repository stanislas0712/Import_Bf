"""Tests de configuration de sécurité (fichiers d'infrastructure et réglages)."""

import re
from pathlib import Path

from django.conf import settings

COMPOSE = Path(settings.BASE_DIR) / "docker-compose.yml"


def test_docker_services_only_listen_on_localhost():
    """Audit H2 : Redis/PostgreSQL/MinIO de dev ne doivent pas être joignables depuis le réseau."""
    ports = re.findall(r'^\s*-\s*"([^"]+)"\s*$', COMPOSE.read_text("utf8"), flags=re.M)
    published = [p for p in ports if re.fullmatch(r"[\d.:]+", p)]
    assert published, "aucun port trouvé dans docker-compose.yml"
    assert all(p.startswith("127.0.0.1:") for p in published), published
