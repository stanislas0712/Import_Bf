"""Sauvegardes : chiffrement, rotation, documents, surveillance, et un vrai cycle pg_dump → restauration."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail
from django.core.checks import run_checks
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management import call_command
from django.utils import timezone

from apps.comptes.models import User
from apps.comptes.tests.outils import login_team
from apps.sauvegardes import chiffrement, services
from apps.sauvegardes.models import BackupRun

KEY = chiffrement.new_key()
OLD_KEY = chiffrement.new_key()


@pytest.fixture(autouse=True)
def backup_storage(settings, tmp_path):
    """Chaque test a son propre dossier de destination et son propre stockage de documents."""
    settings.BACKUP_ENCRYPTION_KEY = KEY
    settings.BACKUP_OLD_ENCRYPTION_KEYS = []
    settings.STORAGES = {
        **settings.STORAGES,
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": tmp_path / "media"},
        },
        "backups": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": tmp_path / "copies"},
        },
    }
    return tmp_path


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser(
        phone="+22670999001", password="pw-solide-123", email="admin@example.bf"
    )


# --- Chiffrement ---------------------------------------------------------------------------


def _roundtrip(tmp_path, data: bytes):
    plain, enc, out = tmp_path / "a", tmp_path / "a.enc", tmp_path / "a.out"
    plain.write_bytes(data)
    chiffrement.encrypt_file(plain, enc)
    chiffrement.decrypt_file(enc, out)
    return enc, out.read_bytes()


@pytest.mark.parametrize("size", [0, 1, 1024 * 1024 + 17])
def test_encryption_roundtrip(tmp_path, size):
    data = bytes(range(256)) * (size // 256) + b"x" * (size % 256)
    enc, back = _roundtrip(tmp_path, data)
    assert back == data
    if size > 64:
        assert data[:64] not in enc.read_bytes()


def test_each_encryption_uses_a_new_nonce(tmp_path):
    plain = tmp_path / "a"
    plain.write_bytes(b"meme contenu")
    chiffrement.encrypt_file(plain, tmp_path / "1")
    chiffrement.encrypt_file(plain, tmp_path / "2")
    assert (tmp_path / "1").read_bytes() != (tmp_path / "2").read_bytes()


@pytest.mark.parametrize("where", ["header", "body", "tag"])
def test_tampered_file_is_refused_and_nothing_is_written(tmp_path, where):
    enc, _ = _roundtrip(tmp_path, b"donnees sensibles " * 100)
    raw = bytearray(enc.read_bytes())
    position = {
        "header": len(chiffrement.MAGIC) + 2,
        "body": chiffrement.HEADER_SIZE + 5,
        "tag": len(raw) - 3,
    }[where]
    raw[position] ^= 0x01
    enc.write_bytes(bytes(raw))
    with pytest.raises(chiffrement.DecryptionError):
        chiffrement.decrypt_file(enc, tmp_path / "sortie")
    assert not (tmp_path / "sortie").exists()


def test_truncated_file_is_refused(tmp_path):
    enc, _ = _roundtrip(tmp_path, b"x" * 5000)
    enc.write_bytes(enc.read_bytes()[:-100])
    with pytest.raises(chiffrement.DecryptionError):
        chiffrement.decrypt_file(enc, tmp_path / "sortie")
    enc.write_bytes(b"court")
    with pytest.raises(chiffrement.DecryptionError, match="tronquée"):
        chiffrement.decrypt_file(enc, tmp_path / "sortie")


def test_unknown_key_is_refused_but_old_keys_still_read(tmp_path, settings):
    settings.BACKUP_ENCRYPTION_KEY = OLD_KEY
    enc, _ = _roundtrip(tmp_path, b"ancienne copie")
    settings.BACKUP_ENCRYPTION_KEY = KEY
    with pytest.raises(chiffrement.DecryptionError, match="clé inconnue"):
        chiffrement.decrypt_file(enc, tmp_path / "sortie")
    settings.BACKUP_OLD_ENCRYPTION_KEYS = [OLD_KEY]
    chiffrement.decrypt_file(enc, tmp_path / "sortie")
    assert (tmp_path / "sortie").read_bytes() == b"ancienne copie"


@pytest.mark.parametrize("value", ["", "pas-du-base64!!", "AAAA"])
def test_missing_or_invalid_key_is_rejected(settings, value):
    settings.BACKUP_ENCRYPTION_KEY = value
    with pytest.raises(ImproperlyConfigured):
        chiffrement.current_key()


def test_key_command_prints_a_valid_key(capsys):
    call_command("generer_cle_sauvegarde")
    key = capsys.readouterr().out.strip()
    assert len(chiffrement._decode(key)) == 32


# --- Rotation ----------------------------------------------------------------------------


def test_retention_keeps_daily_weekly_and_monthly_copies():
    start = datetime(2026, 12, 27, 2, tzinfo=UTC)
    moments = [start - timedelta(days=n) for n in range(400)]
    keep = services.to_keep(moments, daily=14, weekly=8, monthly=12)
    assert all(start - timedelta(days=n) in keep for n in range(14))
    assert start - timedelta(days=20) not in keep or (start - timedelta(days=20)).isoweekday() == 7
    months = {(m.year, m.month) for m in keep}
    assert len(months) == 12
    assert len(keep) <= 14 + 8 + 12
    assert start - timedelta(days=399) not in keep


def test_retention_always_keeps_the_latest():
    only = [datetime(2026, 1, 1, tzinfo=UTC)]
    assert services.to_keep(only, daily=0, weekly=0, monthly=0) == set(only)


def test_prune_deletes_old_copies_and_their_manifests(db, settings):
    settings.BACKUP_KEEP_DAILY, settings.BACKUP_KEEP_WEEKLY, settings.BACKUP_KEEP_MONTHLY = 2, 0, 0
    target = storages["backups"]
    for day in (20, 21, 22, 23):
        stem = f"base/importfaso-202612{day}-020000"
        target.save(f"{stem}.dump.enc", ContentFile(b"x"))
        target.save(f"{stem}.json", ContentFile(b"{}"))
    target.save("base/autre-fichier.txt", ContentFile(b"garde"))
    run = services.prune()
    assert run.status == BackupRun.Status.SUCCESS
    assert sorted(target.listdir("base")[1]) == [
        "autre-fichier.txt",
        "importfaso-20261222-020000.dump.enc",
        "importfaso-20261222-020000.json",
        "importfaso-20261223-020000.dump.enc",
        "importfaso-20261223-020000.json",
    ]
    assert len(run.details["removed"]) == 2


# --- Documents ---------------------------------------------------------------------------


def test_documents_are_copied_encrypted_and_incrementally(db, tmp_path):
    media = storages["default"]
    media.save("produits/a.jpg", ContentFile(b"photo A"))
    media.save("factures/2026/b.pdf", ContentFile(b"facture B"))

    first = services.backup_documents()
    assert first.details["default"] == {"copied": 2, "unchanged": 0, "total": 2}
    copy = tmp_path / "copies" / "documents" / "default" / "produits" / "a.jpg.enc"
    assert b"photo A" not in copy.read_bytes()
    chiffrement.decrypt_file(copy, tmp_path / "clair")
    assert (tmp_path / "clair").read_bytes() == b"photo A"

    assert services.backup_documents().details["default"]["copied"] == 0
    media.delete("produits/a.jpg")
    media.save("produits/a.jpg", ContentFile(b"photo A, nouvelle version"))
    media.save("produits/c.jpg", ContentFile(b"photo C"))
    third = services.backup_documents()
    assert third.details["default"] == {"copied": 2, "unchanged": 1, "total": 3}
    media.delete("produits/c.jpg")
    services.backup_documents()
    assert (
        tmp_path / "copies" / "documents" / "default" / "produits" / "c.jpg.enc"
    ).exists()  # jamais effacé


# --- Échecs et surveillance ------------------------------------------------------------------


def test_failed_backup_is_recorded_and_emailed_to_admins_only(
    db, admin_user, settings, django_capture_on_commit_callbacks
):
    User.objects.create_user(
        phone="+22670999002", email="gestion@example.bf", role=User.Role.MANAGER, is_staff=True
    )
    settings.BACKUP_PG_BIN_DIR = str(settings.BASE_DIR / "dossier-inexistant")
    with (
        django_capture_on_commit_callbacks(execute=True),
        pytest.raises(services.BackupError, match="pg_dump introuvable"),
    ):
        services.backup_database()
    run = BackupRun.objects.get()
    assert run.status == BackupRun.Status.FAILED and "pg_dump" in run.error
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["admin@example.bf"]
    assert "Sauvegarde échouée" in mail.outbox[0].subject


def test_backup_without_key_fails_cleanly(db, settings):
    settings.BACKUP_ENCRYPTION_KEY = ""
    with pytest.raises(services.BackupError):
        services.backup_database()
    assert BackupRun.objects.get().status == BackupRun.Status.FAILED


def test_freshness_alerts(db, admin_user, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        problems = services.check_freshness()
    assert len(problems) == 2 and len(mail.outbox) == 1
    now = timezone.now()
    for kind in (BackupRun.Kind.DATABASE, BackupRun.Kind.VERIFY):
        BackupRun.objects.create(kind=kind, status=BackupRun.Status.SUCCESS, started_at=now, finished_at=now)
    assert services.freshness_problems() == []
    assert len(services.freshness_problems(now + timedelta(hours=27))) == 1
    assert len(services.freshness_problems(now + timedelta(days=9))) == 2


def test_history_is_read_only_in_admin(client, admin_user):
    run = BackupRun.objects.create(
        kind=BackupRun.Kind.DATABASE, status=BackupRun.Status.SUCCESS, size_bytes=2_500_000
    )
    login_team(client, admin_user)
    listing = client.get("/admin/backups/backuprun/")
    assert listing.status_code == 200 and "2.4 Mo" in listing.content.decode()
    assert client.get("/admin/backups/backuprun/add/").status_code == 403
    assert client.post(f"/admin/backups/backuprun/{run.pk}/delete/").status_code == 403


def test_dashboard_shows_backups_to_admins_only(client, admin_user):
    login_team(client, admin_user)
    html = client.get("/admin/tableau-de-bord/").content.decode()
    assert "Sauvegardes" in html and "Aucune sauvegarde réussie" in html
    manager = User.objects.create_user(phone="+22670999003", password="pw-solide-123", role=User.Role.MANAGER)
    client.logout()
    login_team(client, manager)
    assert "Aucune sauvegarde réussie" not in client.get("/admin/tableau-de-bord/").content.decode()


def test_production_checks(settings):
    settings.IS_PRODUCTION = True
    settings.DEBUG = False
    settings.BACKUP_ENCRYPTION_KEY = ""
    settings.STORAGES = {
        **settings.STORAGES,
        "private": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": {"bucket_name": "site-prive"}},
        "backups": {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": {"bucket_name": "site-prive"}},
    }
    ids = {message.id for message in run_checks() if message.id.startswith("sauvegardes.")}
    assert {"sauvegardes.E001", "sauvegardes.E003"} <= ids
    settings.STORAGES["backups"]["OPTIONS"]["bucket_name"] = ""
    assert "sauvegardes.E005" in {message.id for message in run_checks()}


# --- Cycle réel : pg_dump, chiffrement, restauration dans une base temporaire -----------------


def _pg_available():
    try:
        return all(services.pg_tool(tool) for tool in ("pg_dump", "pg_restore", "psql"))
    except services.BackupError:
        return False


@pytest.mark.skipif(not _pg_available(), reason="client PostgreSQL absent")
def test_real_backup_then_verified_restore(transactional_db, tmp_path):
    from apps.journal.models import AuditLog

    AuditLog.objects.create(action=AuditLog.Action.choices[0][0], note="ligne à retrouver après restauration")
    run = services.backup_database()
    assert run.status == BackupRun.Status.SUCCESS and run.size_bytes > 0
    manifest = json.loads((tmp_path / "copies" / services._manifest_name(run.name)).read_text())
    assert manifest["counts"]["audit_auditlog"] == 1
    assert manifest["sha256_encrypted"] == run.sha256

    check = services.verify_latest()
    assert check.status == BackupRun.Status.SUCCESS
    assert check.details["restored"]["audit_auditlog"] == 1

    # Fichier altéré à destination : la vérification le refuse.
    copy = tmp_path / "copies" / run.name
    raw = bytearray(copy.read_bytes())
    raw[100] ^= 1
    copy.write_bytes(bytes(raw))
    with pytest.raises(services.BackupError, match="altéré"):
        services.verify_latest()


@pytest.mark.skipif(not _pg_available(), reason="client PostgreSQL absent")
def test_restore_refuses_a_non_empty_database(transactional_db, settings):
    run = services.backup_database()
    with pytest.raises(services.BackupError, match="contient déjà"):
        services.restore(run.name, settings.DATABASES["default"]["NAME"])


def test_dashboard_hides_a_failure_followed_by_a_success(client, admin_user):
    now = timezone.now()
    BackupRun.objects.create(
        kind=BackupRun.Kind.VERIFY, status=BackupRun.Status.FAILED, started_at=now - timedelta(hours=1)
    )
    login_team(client, admin_user)
    assert "Dernier échec" in client.get("/admin/tableau-de-bord/").content.decode()
    BackupRun.objects.create(
        kind=BackupRun.Kind.VERIFY, status=BackupRun.Status.SUCCESS, started_at=now, finished_at=now
    )
    assert "Dernier échec" not in client.get("/admin/tableau-de-bord/").content.decode()
