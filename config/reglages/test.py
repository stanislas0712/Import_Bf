"""Réglages pour pytest."""

import tempfile

from .dev import *  # noqa: F401,F403

# Photos des tests : dossier temporaire, jamais media/ du projet.
MEDIA_ROOT = tempfile.mkdtemp(prefix="importfaso-tests-")

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
CELERY_TASK_ALWAYS_EAGER = True
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
# Django force DEBUG=False pendant les tests : l'agrégateur simulé est autorisé explicitement.
PAYMENT_ALLOW_SIMULATED = True
# Icône inconnue = erreur en test (en production : icône neutre + journal).
ICONS_STRICT = True
