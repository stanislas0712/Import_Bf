"""Réglages pour pytest."""

import tempfile

from .dev import *  # noqa: F401,F403

# Photos des tests : dossier temporaire, jamais media/ du projet.
MEDIA_ROOT = tempfile.mkdtemp(prefix="importfaso-tests-")
STORAGES = {
    **STORAGES,  # noqa: F405
    "private": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": tempfile.mkdtemp(prefix="importfaso-prive-tests-")},
    },
    "backups": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": tempfile.mkdtemp(prefix="importfaso-sauvegardes-tests-")},
    },
}
# Clé de test uniquement (32 octets nuls) : jamais utilisée hors des tests.
BACKUP_ENCRYPTION_KEY = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CELERY_TASK_ALWAYS_EAGER = True
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
# Django force DEBUG=False pendant les tests : l'agrégateur simulé est autorisé explicitement.
PAYMENT_ALLOW_SIMULATED = True
# Icône inconnue = erreur en test (en production : icône neutre + journal).
ICONS_STRICT = True
