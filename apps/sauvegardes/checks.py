"""Contrôles au démarrage : en production, pas de mise en service sans sauvegardes possibles."""

import shutil

from django.conf import settings
from django.core.checks import Error, Warning, register
from django.core.exceptions import ImproperlyConfigured


@register()
def backup_settings(app_configs, **kwargs):
    if not getattr(settings, "IS_PRODUCTION", False):
        return []
    from . import chiffrement

    problems = []
    try:
        chiffrement.current_key()
        chiffrement.known_keys()
    except ImproperlyConfigured as exc:
        problems.append(Error(str(exc), hint="manage.py generer_cle_sauvegarde", id="sauvegardes.E001"))
    backend = settings.STORAGES.get("backups", {})
    if not backend:
        problems.append(Error("Aucun stockage « backups » configuré.", id="sauvegardes.E002"))
    else:
        bucket = backend.get("OPTIONS", {}).get("bucket_name")
        others = {
            settings.STORAGES[alias].get("OPTIONS", {}).get("bucket_name")
            for alias in ("default", "private")
            if alias in settings.STORAGES
        }
        if backend.get("BACKEND", "").endswith("FileSystemStorage"):
            problems.append(
                Warning(
                    "Sauvegardes sur le disque du serveur : perdues avec lui.",
                    hint="BACKUP_S3_BUCKET : un bucket chez un autre fournisseur ou sur un autre compte.",
                    id="sauvegardes.W001",
                )
            )
        elif not bucket:
            problems.append(
                Error("BACKUP_S3_BUCKET manquant : nulle part où sauvegarder.", id="sauvegardes.E005")
            )
        elif bucket in others:
            problems.append(
                Error("Le bucket des sauvegardes doit être distinct de ceux du site.", id="sauvegardes.E003")
            )
    folder = settings.BACKUP_PG_BIN_DIR
    for tool in ("pg_dump", "pg_restore", "psql"):
        if not (shutil.which(tool, path=folder) if folder else shutil.which(tool)):
            problems.append(
                Error(
                    f"{tool} introuvable : sauvegarde impossible.",
                    hint="BACKUP_PG_BIN_DIR",
                    id="sauvegardes.E004",
                )
            )
    return problems
