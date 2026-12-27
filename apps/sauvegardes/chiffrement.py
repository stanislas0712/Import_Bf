"""Chiffrement des sauvegardes : AES-256-GCM (bibliothèque cryptography), fichier par fichier.

Format : en-tête (MAGIC, empreinte de la clé, nonce de 12 octets), données chiffrées, puis
étiquette d'authentification de 16 octets. L'en-tête est authentifié avec les données : un
fichier modifié, tronqué ou chiffré avec une autre clé est refusé. Le déchiffrement écrit dans
un fichier temporaire et ne le livre qu'une fois l'étiquette vérifiée.

Clé : BACKUP_ENCRYPTION_KEY, 32 octets encodés en base64 (`manage.py generer_cle_sauvegarde`).
Les anciennes clés (BACKUP_OLD_ENCRYPTION_KEYS) servent seulement à relire d'anciennes copies.
Perdre la clé, c'est perdre les sauvegardes : elle se garde hors du serveur et hors des copies.
"""

import base64
import binascii
import hashlib
import os
import secrets
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

MAGIC = b"IFSAUV1\n"
NONCE_SIZE = 12
TAG_SIZE = 16
FINGERPRINT_SIZE = 8
HEADER_SIZE = len(MAGIC) + FINGERPRINT_SIZE + NONCE_SIZE
CHUNK = 1024 * 1024


class DecryptionError(Exception):
    """Fichier altéré, tronqué, ou chiffré avec une clé inconnue."""


def new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def _decode(value: str) -> bytes:
    try:
        key = base64.urlsafe_b64decode(value.strip().encode())
    except (binascii.Error, ValueError) as exc:
        raise ImproperlyConfigured("Clé de sauvegarde illisible (base64 attendu).") from exc
    if len(key) != 32:
        raise ImproperlyConfigured("La clé de sauvegarde doit faire 32 octets (AES-256).")
    return key


def fingerprint(key: bytes) -> bytes:
    return hashlib.sha256(b"importfaso-sauvegarde" + key).digest()[:FINGERPRINT_SIZE]


def current_key() -> bytes:
    value = getattr(settings, "BACKUP_ENCRYPTION_KEY", "")
    if not value:
        raise ImproperlyConfigured("BACKUP_ENCRYPTION_KEY manquante : aucune sauvegarde chiffrée possible.")
    return _decode(value)


def known_keys() -> dict[bytes, bytes]:
    values = [settings.BACKUP_ENCRYPTION_KEY, *getattr(settings, "BACKUP_OLD_ENCRYPTION_KEYS", [])]
    keys = [_decode(v) for v in values if v]
    return {fingerprint(key): key for key in keys}


def encrypt_file(source: Path, target: Path) -> None:
    key = current_key()
    nonce = os.urandom(NONCE_SIZE)
    header = MAGIC + fingerprint(key) + nonce
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(header)
    with open(source, "rb") as src, open(target, "wb") as out:
        out.write(header)
        while chunk := src.read(CHUNK):
            out.write(encryptor.update(chunk))
        out.write(encryptor.finalize())
        out.write(encryptor.tag)


def decrypt_file(source: Path, target: Path) -> None:
    size = os.path.getsize(source)
    if size < HEADER_SIZE + TAG_SIZE:
        raise DecryptionError("Fichier trop court : sauvegarde tronquée.")
    with open(source, "rb") as src:
        header = src.read(HEADER_SIZE)
        if not header.startswith(MAGIC):
            raise DecryptionError("Ce fichier n'est pas une sauvegarde chiffrée ImportFaso.")
        key = known_keys().get(header[len(MAGIC) : len(MAGIC) + FINGERPRINT_SIZE])
        if key is None:
            raise DecryptionError("Sauvegarde chiffrée avec une clé inconnue.")
        nonce = header[-NONCE_SIZE:]
        src.seek(size - TAG_SIZE)
        tag = src.read(TAG_SIZE)
        src.seek(HEADER_SIZE)
        decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        decryptor.authenticate_additional_data(header)
        remaining = size - HEADER_SIZE - TAG_SIZE
        try:
            with open(target, "wb") as out:
                while remaining > 0:
                    chunk = src.read(min(CHUNK, remaining))
                    remaining -= len(chunk)
                    out.write(decryptor.update(chunk))
                decryptor.finalize()
        except Exception as exc:
            Path(target).unlink(missing_ok=True)
            if isinstance(exc, OSError):
                raise
            raise DecryptionError("Sauvegarde altérée : authentification refusée.") from exc
