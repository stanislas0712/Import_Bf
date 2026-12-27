"""Sauvegardes : base PostgreSQL et documents, chiffrées, hors du serveur, restauration testée.

Destination : le stockage « backups » (STORAGES) — un dossier local en développement, un
bucket S3 distinct en production (autre compte ou autre fournisseur, accès en écriture seule
recommandé). Organisation :

    base/importfaso-AAAAMMJJ-HHMMSS.dump.enc   copie chiffrée de `pg_dump --format=custom`
    base/importfaso-AAAAMMJJ-HHMMSS.json       manifeste : empreintes, comptages, migrations
    documents/<stockage>/<chemin>.enc          documents, copiés une fois puis à chaque changement
    documents/<stockage>/_index.json           tailles déjà copiées (copie incrémentale)

Une sauvegarde n'est fiable que si sa restauration a été testée : verify_latest() la restaure
dans une base temporaire et contrôle son contenu, chaque semaine (tâche Celery).

Les outils PostgreSQL sont appelés sans shell, arguments en liste, binaires résolus par chemin.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess  # nosec B404
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import environ
import psycopg
from django.conf import settings
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.db import connections
from django.utils import timezone
from psycopg import sql

from . import chiffrement
from .models import BackupRun

logger = logging.getLogger(__name__)

STORAGE_ALIAS = "backups"
DB_DIR = "base"
DOC_DIR = "documents"
NAME_RE = re.compile(r"^importfaso-(\d{8}-\d{6})\.dump\.enc$")
STAMP = "%Y%m%d-%H%M%S"
# Tables contrôlées après restauration. Leurs lignes ne sont jamais supprimées (registre,
# factures, commandes…) : la copie restaurée en contient au moins autant que le comptage fait
# juste avant le `pg_dump`.
CHECKED_MODELS = [
    "orders.Order",
    "orders.Invoice",
    "orders.CreditNote",
    "orders.OrderStatusLog",
    "payments.Payment",
    "payments.LedgerEntry",
    "catalog.Product",
    "audit.AuditLog",
]
PERMISSION = "backups.view_backuprun"
Kind, Status = BackupRun.Kind, BackupRun.Status


class BackupError(Exception):
    pass


# --- Outils --------------------------------------------------------------------------------


def storage():
    return storages[STORAGE_ALIAS]


def pg_tool(name: str) -> str:
    """Chemin de pg_dump / pg_restore / psql : BACKUP_PG_BIN_DIR, sinon le PATH."""
    folder = settings.BACKUP_PG_BIN_DIR
    found = shutil.which(name, path=folder) if folder else shutil.which(name)
    if not found:
        raise BackupError(f"{name} introuvable : installer le client PostgreSQL ou régler BACKUP_PG_BIN_DIR.")
    return found


def _server(params: dict) -> tuple[list[str], dict]:
    """Arguments de connexion et environnement : le mot de passe passe par PGPASSWORD,
    jamais sur la ligne de commande (visible par les autres processus)."""
    args = ["--host", str(params.get("HOST") or "localhost"), "--port", str(params.get("PORT") or 5432)]
    args += ["--username", str(params["USER"])]
    env = {**os.environ, "PGPASSWORD": str(params.get("PASSWORD") or ""), "PGCONNECT_TIMEOUT": "10"}
    return args, env


def _run(command: list[str], env: dict) -> None:
    try:
        result = subprocess.run(  # nosec B603
            command, env=env, capture_output=True, text=True, timeout=settings.BACKUP_TIMEOUT, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise BackupError(f"{Path(command[0]).name} : délai dépassé ({settings.BACKUP_TIMEOUT} s).") from exc
    if result.returncode != 0:
        raise BackupError(f"{Path(command[0]).name} a échoué : {result.stderr.strip()[-1500:]}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _db_params(alias="default") -> dict:
    return dict(connections[alias].settings_dict)


def _verify_server() -> dict:
    """Serveur où la restauration est testée : BACKUP_VERIFY_DATABASE_URL, sinon celui de la base."""
    url = settings.BACKUP_VERIFY_DATABASE_URL
    return environ.Env.db_url_config(url) if url else _db_params()


def _connect(params: dict, dbname: str):
    return psycopg.connect(
        host=params.get("HOST") or "localhost",
        port=params.get("PORT") or 5432,
        user=params["USER"],
        password=params.get("PASSWORD") or "",
        dbname=dbname,
        autocommit=True,
        connect_timeout=10,
    )


def _tables() -> list[str]:
    from django.apps import apps

    return [apps.get_model(label)._meta.db_table for label in CHECKED_MODELS]


def _snapshot(cursor) -> dict:
    """Comptages des tables contrôlées et liste des migrations appliquées."""
    counts = {}
    for table in _tables():
        cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table)))
        counts[table] = cursor.fetchone()[0]
    cursor.execute("SELECT app || '.' || name FROM django_migrations ORDER BY app, name")
    migrations = [row[0] for row in cursor.fetchall()]
    return {
        "counts": counts,
        "migrations": len(migrations),
        "migrations_sha256": hashlib.sha256("\n".join(migrations).encode()).hexdigest(),
    }


def _finish(run: BackupRun, status, **fields):
    for name, value in fields.items():
        setattr(run, name, value)
    run.status, run.finished_at = status, timezone.now()
    run.save()
    return run


def _failed(run: BackupRun, exc: Exception):
    _finish(run, Status.FAILED, error=str(exc)[:4000])
    logger.error("Sauvegarde (%s) échouée : %s", run.kind, exc)
    from apps.notifications import services as notifications

    notifications.email_team(
        f"Sauvegarde échouée : {run.get_kind_display().lower()}",
        f"{run.get_kind_display()} du {timezone.localtime(run.started_at):%d/%m/%Y %H:%M} : échec.\n"
        f"{str(exc)[:1500]}\n\nAdmin › Sauvegardes pour l'historique.",
        permission=PERMISSION,
    )


def _save(name: str, path: Path) -> str:
    """Enregistre un fichier sous ce nom exact (un fichier du même nom est remplacé)."""
    target = storage()
    if target.exists(name):
        target.delete(name)
    with open(path, "rb") as handle:
        return target.save(name, File(handle, name=Path(name).name))


def _save_bytes(name: str, content: bytes) -> str:
    target = storage()
    if target.exists(name):
        target.delete(name)
    return target.save(name, ContentFile(content, name=Path(name).name))


def _download(name: str, path: Path) -> None:
    with storage().open(name, "rb") as src, open(path, "wb") as out:
        shutil.copyfileobj(src, out, 1024 * 1024)


# --- Base de données -------------------------------------------------------------------------


def backup_database() -> BackupRun:
    run = BackupRun.objects.create(kind=Kind.DATABASE)
    try:
        params = _db_params()
        args, env = _server(params)
        with connections["default"].cursor() as cursor:
            snapshot = _snapshot(cursor)
        stamp = timezone.now().strftime(STAMP)
        with tempfile.TemporaryDirectory(prefix="importfaso-sauvegarde-") as tmp:
            dump, encrypted = Path(tmp) / "base.dump", Path(tmp) / "base.dump.enc"
            _run(
                [
                    pg_tool("pg_dump"),
                    *args,
                    "--format=custom",
                    "--compress=6",
                    "--file",
                    str(dump),
                    params["NAME"],
                ],
                env,
            )
            plain_sha = _sha256(dump)
            chiffrement.encrypt_file(dump, encrypted)
            encrypted_sha, size = _sha256(encrypted), encrypted.stat().st_size
            name = _save(f"{DB_DIR}/importfaso-{stamp}.dump.enc", encrypted)
        manifest = {
            "format": 1,
            "file": name,
            "created_at": timezone.now().isoformat(),
            "database": params["NAME"],
            "sha256_encrypted": encrypted_sha,
            "sha256_dump": plain_sha,
            "size": size,
            **snapshot,
        }
        _save_bytes(_manifest_name(name), json.dumps(manifest, indent=2).encode())
        return _finish(
            run, Status.SUCCESS, name=name, size_bytes=size, sha256=encrypted_sha, details=snapshot
        )
    except Exception as exc:
        _failed(run, exc)
        raise BackupError(str(exc)) from exc


def _manifest_name(name: str) -> str:
    return name.removesuffix(".dump.enc") + ".json"


def database_backups() -> list[tuple[datetime, str]]:
    """Copies de la base présentes à destination, de la plus récente à la plus ancienne."""
    try:
        filenames = storage().listdir(DB_DIR)[1]
    except FileNotFoundError:  # aucune copie encore
        return []
    found = []
    for filename in filenames:
        if match := NAME_RE.match(filename):
            moment = datetime.strptime(match.group(1), STAMP).replace(tzinfo=UTC)
            found.append((moment, f"{DB_DIR}/{filename}"))
    return sorted(found, reverse=True)


def to_keep(moments: list[datetime], *, daily: int, weekly: int, monthly: int) -> set[datetime]:
    """Rotation grand-père / père / fils : la plus récente de chacun des `daily` derniers jours,
    des `weekly` dernières semaines et des `monthly` derniers mois ; toujours la plus récente."""
    ordered = sorted(moments, reverse=True)
    keep = set(ordered[:1])
    for size, period in (
        (daily, lambda m: m.date()),
        (weekly, lambda m: m.isocalendar()[:2]),
        (monthly, lambda m: (m.year, m.month)),
    ):
        seen = []
        for moment in ordered:
            key = period(moment)
            if key in seen:
                continue
            if len(seen) == size:
                break
            seen.append(key)
            keep.add(moment)
    return keep


def prune() -> BackupRun:
    run = BackupRun.objects.create(kind=Kind.PRUNE)
    try:
        backups = database_backups()
        keep = to_keep(
            [moment for moment, _ in backups],
            daily=settings.BACKUP_KEEP_DAILY,
            weekly=settings.BACKUP_KEEP_WEEKLY,
            monthly=settings.BACKUP_KEEP_MONTHLY,
        )
        removed = []
        for moment, name in backups:
            if moment not in keep:
                for path in (name, _manifest_name(name)):
                    if storage().exists(path):
                        storage().delete(path)
                removed.append(name)
        return _finish(run, Status.SUCCESS, details={"kept": len(backups) - len(removed), "removed": removed})
    except Exception as exc:
        _failed(run, exc)
        raise BackupError(str(exc)) from exc


# --- Documents ---------------------------------------------------------------------------


def _walk(source, folder=""):
    directories, files = source.listdir(folder)
    for filename in files:
        yield f"{folder}/{filename}" if folder else filename
    for directory in directories:
        yield from _walk(source, f"{folder}/{directory}" if folder else directory)


def backup_documents() -> BackupRun:
    """Copie chiffrée des fichiers nouveaux ou modifiés de chaque stockage de documents.
    Rien n'est jamais effacé de la destination (les documents ont une durée légale de garde)."""
    run = BackupRun.objects.create(kind=Kind.DOCUMENTS)
    try:
        report = {}
        for alias in settings.BACKUP_DOCUMENT_STORAGES:
            if alias not in settings.STORAGES:
                continue
            source = storages[alias]
            index_name = f"{DOC_DIR}/{alias}/_index.json"
            index = json.loads(storage().open(index_name).read()) if storage().exists(index_name) else {}
            copied = skipped = 0
            with tempfile.TemporaryDirectory(prefix="importfaso-documents-") as tmp:
                plain, encrypted = Path(tmp) / "doc", Path(tmp) / "doc.enc"
                for path in _walk(source):
                    size = source.size(path)
                    if index.get(path) == size:
                        skipped += 1
                        continue
                    with source.open(path, "rb") as src, open(plain, "wb") as out:
                        shutil.copyfileobj(src, out, 1024 * 1024)
                    chiffrement.encrypt_file(plain, encrypted)
                    _save(f"{DOC_DIR}/{alias}/{path}.enc", encrypted)
                    index[path] = size
                    copied += 1
            _save_bytes(index_name, json.dumps(index, indent=1, sort_keys=True).encode())
            report[alias] = {"copied": copied, "unchanged": skipped, "total": len(index)}
        return _finish(run, Status.SUCCESS, details=report)
    except Exception as exc:
        _failed(run, exc)
        raise BackupError(str(exc)) from exc


# --- Restauration --------------------------------------------------------------------------


def _fetch(name: str, folder: Path) -> tuple[Path, dict]:
    """Télécharge une copie, contrôle son empreinte, la déchiffre. Renvoie le dump et le manifeste."""
    manifest = json.loads(storage().open(_manifest_name(name)).read())
    encrypted, dump = folder / "base.dump.enc", folder / "base.dump"
    _download(name, encrypted)
    if _sha256(encrypted) != manifest["sha256_encrypted"]:
        raise BackupError(f"{name} : empreinte différente du manifeste (fichier altéré).")
    chiffrement.decrypt_file(encrypted, dump)
    if _sha256(dump) != manifest["sha256_dump"]:
        raise BackupError(f"{name} : contenu déchiffré différent de l'original.")
    encrypted.unlink()
    return dump, manifest


def _restore_into(dump: Path, server: dict, dbname: str, *, clean=False) -> None:
    """pg_restore produit un script SQL, rejoué par psql en une seule transaction : en cas
    d'erreur, la base cible reste telle qu'elle était.

    Un client PostgreSQL plus récent que le serveur écrit en tête des réglages que ce dernier
    ne connaît pas (`SET transaction_timeout`, PostgreSQL 17) : ils sont retirés de l'en-tête
    seulement, et seulement pour un serveur plus ancien."""
    args, env = _server(server)
    with _connect(server, dbname) as conn:
        server_version = conn.info.server_version
    script, filtered = dump.with_suffix(".sql"), dump.with_suffix(".filtre.sql")
    command = [pg_tool("pg_restore"), "--no-owner", "--no-privileges", "--file", str(script)]
    if clean:
        command += ["--clean", "--if-exists"]
    _run([*command, str(dump)], env)
    unknown = {b"SET transaction_timeout = 0;"} if server_version < 170000 else set()
    with open(script, "rb") as src, open(filtered, "wb") as out:
        for number, line in enumerate(src):
            if number < 50 and line.strip() in unknown:
                continue
            out.write(line)
    script.unlink()
    _run(
        [
            pg_tool("psql"),
            *args,
            "--no-psqlrc",
            "--quiet",
            "--set",
            "ON_ERROR_STOP=1",
            "--single-transaction",
            "--dbname",
            dbname,
            "--file",
            str(filtered),
        ],
        env,
    )
    filtered.unlink()


def latest_name() -> str:
    backups = database_backups()
    if not backups:
        raise BackupError("Aucune sauvegarde de la base à destination.")
    return backups[0][1]


def verify_latest(name: str | None = None) -> BackupRun:
    """Restaure la copie dans une base temporaire, contrôle son contenu, puis la supprime."""
    run = BackupRun.objects.create(kind=Kind.VERIFY)
    temporary = None
    server = _verify_server()
    try:
        name = name or latest_name()
        run.name = name
        with tempfile.TemporaryDirectory(prefix="importfaso-verification-") as tmp:
            dump, manifest = _fetch(name, Path(tmp))
            temporary = f"verif_sauvegarde_{timezone.now():%Y%m%d%H%M%S}"
            with _connect(server, server["NAME"]) as admin:
                admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(temporary)))
            _restore_into(dump, server, temporary)
        with _connect(server, temporary) as restored, restored.cursor() as cursor:
            found = _snapshot(cursor)
        problems = [
            f"{table} : {found['counts'].get(table, 0)} restaurée(s), au moins {expected} attendue(s)"
            for table, expected in manifest["counts"].items()
            if found["counts"].get(table, 0) < expected
        ]
        if found["migrations_sha256"] != manifest["migrations_sha256"]:
            problems.append("Migrations restaurées différentes de celles de la base sauvegardée.")
        details = {"backup": name, "expected": manifest["counts"], "restored": found["counts"]}
        if problems:
            raise BackupError("Restauration incomplète : " + " ; ".join(problems))
        return _finish(run, Status.SUCCESS, sha256=manifest["sha256_encrypted"], details=details)
    except Exception as exc:
        _failed(run, exc)
        raise BackupError(str(exc)) from exc
    finally:
        if temporary:
            try:
                with _connect(server, server["NAME"]) as admin:
                    admin.execute(
                        sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(temporary))
                    )
            except psycopg.Error as exc:  # la base temporaire restera : signalé, pas bloquant
                logger.error("Base temporaire %s non supprimée : %s", temporary, exc)


def restore(name: str, dbname: str, *, replace=False) -> dict:
    """Restaure une copie dans la base `dbname` du serveur de l'application.

    Par défaut la base cible doit être vide (une base neuve, créée pour l'occasion) : la base en
    service n'est jamais écrasée par erreur. `replace` remplace son contenu, en une transaction.
    """
    server = _db_params()
    with _connect(server, dbname) as target, target.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
        tables = cursor.fetchone()[0]
    if tables and not replace:
        raise BackupError(
            f"La base {dbname} contient déjà {tables} table(s) : restaurez dans une base neuve."
        )
    with tempfile.TemporaryDirectory(prefix="importfaso-restauration-") as tmp:
        dump, manifest = _fetch(name, Path(tmp))
        _restore_into(dump, server, dbname, clean=bool(tables))
    return manifest


# --- Surveillance --------------------------------------------------------------------------


def last_success(kind) -> BackupRun | None:
    return BackupRun.objects.filter(kind=kind, status=Status.SUCCESS).order_by("-finished_at").first()


def freshness_problems(now=None) -> list[str]:
    now = now or timezone.now()
    problems = []
    database = last_success(Kind.DATABASE)
    if database is None or database.finished_at < now - timedelta(hours=settings.BACKUP_MAX_AGE_HOURS):
        problems.append(
            f"Aucune sauvegarde réussie de la base depuis plus de {settings.BACKUP_MAX_AGE_HOURS} h."
        )
    verified = last_success(Kind.VERIFY)
    if verified is None or verified.finished_at < now - timedelta(days=settings.BACKUP_VERIFY_MAX_AGE_DAYS):
        problems.append(
            "Aucune restauration testée avec succès depuis plus de "
            f"{settings.BACKUP_VERIFY_MAX_AGE_DAYS} jours."
        )
    return problems


def check_freshness() -> list[str]:
    problems = freshness_problems()
    if problems:
        from apps.notifications import services as notifications

        notifications.email_team(
            "Sauvegardes en retard", "\n".join(problems) + "\n\nAdmin › Sauvegardes.", permission=PERMISSION
        )
    return problems
