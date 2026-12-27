"""Réglages de développement local."""

import ipaddress

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403
from .base import BASE_DIR, env

DEBUG = env.bool("DJANGO_DEBUG", default=True)
# Adresses de notification et de retour données à l'agrégateur (jamais déduites de la requête).
SITE_URL = env("SITE_URL", default="http://127.0.0.1:8000")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])


def _is_local_host(host: str) -> bool:
    if host in {"localhost", "testserver", ".localhost"}:
        return True
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address.is_loopback or address.is_private


# Garde-fou : ces réglages (DEBUG, code SMS affiché) ne doivent jamais servir un vrai
# domaine. Les adresses du réseau local restent permises (test sur téléphone en Wi-Fi).
_public_hosts = [h for h in ALLOWED_HOSTS if not _is_local_host(h)]
if _public_hosts:
    raise ImproperlyConfigured(
        f"Réglages de développement utilisés pour {', '.join(_public_hosts)} : "
        "utiliser DJANGO_SETTINGS_MODULE=config.reglages.prod sur un serveur."
    )

# Affiche le code SMS à l'écran (aucune passerelle SMS en local). Jamais en production.
OTP_SHOW_CODE = env.bool("OTP_SHOW_CODE", default=True)

# En local, les fichiers vont sur le disque ; S3/MinIO est réservé à la prod.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    # Documents internes (preuves d'achat…) : hors de media/, servis seulement par une vue
    # qui vérifie les droits (en production : bucket privé, voir prod.py).
    "private": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": BASE_DIR / "prive", "base_url": "/prive-non-servi/"},
    },
    # Copies chiffrées, dans un dossier ignoré par git.
    "backups": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": BASE_DIR / "sauvegardes"},
    },
}

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Par défaut en local, les tâches Celery s'exécutent tout de suite, sans worker.
# Mettre CELERY_TASK_ALWAYS_EAGER=False dans .env pour tester avec un vrai worker.
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=True)
