"""Connexion des clients par code OTP envoyé par SMS.

Limites (cahier des charges, § 5) : un code expire après OTP_TTL, au plus
OTP_MAX_ATTEMPTS essais par code, au plus OTP_MAX_SENDS envois par numéro et par
adresse IP sur OTP_SEND_WINDOW.
"""

import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import F
from django.utils import timezone

from .models import PhoneOTP

logger = logging.getLogger(__name__)

OTP_TTL = timedelta(minutes=5)
OTP_MAX_ATTEMPTS = 5
OTP_MAX_SENDS = 3
OTP_SEND_WINDOW = 600  # secondes


class OTPError(Exception):
    pass


def normalize_phone(raw: str) -> str:
    """Numéro burkinabè au format international (+226 suivi de 8 chiffres)."""
    digits = re.sub(r"[^\d+]", "", raw or "")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if re.fullmatch(r"\d{8}", digits):
        digits = "+226" + digits
    if not re.fullmatch(r"\+\d{8,15}", digits):
        raise OTPError("Numéro de téléphone invalide. Exemple : 70 12 34 56.")
    return digits


def _hash(phone: str, code: str) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def _hit_limit(key: str) -> bool:
    """Incrémente le compteur ; True si la limite d'envois est dépassée."""
    cache.add(key, 0, OTP_SEND_WINDOW)
    try:
        count = cache.incr(key)
    except ValueError:
        cache.set(key, 1, OTP_SEND_WINDOW)
        count = 1
    return count > OTP_MAX_SENDS


def request_otp(phone: str, ip: str | None = None) -> str:
    """Crée et envoie un code. Renvoie le code (affiché uniquement en développement)."""
    if _hit_limit(f"otp-send:phone:{phone}") or (ip and _hit_limit(f"otp-send:ip:{ip}")):
        raise OTPError("Trop de codes demandés. Réessayez dans 10 minutes.")
    code = f"{secrets.randbelow(1_000_000):06d}"
    PhoneOTP.objects.filter(phone=phone, used_at__isnull=True).update(used_at=timezone.now())
    PhoneOTP.objects.create(phone=phone, code_hash=_hash(phone, code), expires_at=timezone.now() + OTP_TTL)

    from .tasks import send_sms

    send_sms.delay(phone, f"Votre code de connexion : {code}. Il expire dans 5 minutes.")
    return code


def verify_otp(phone: str, code: str) -> bool:
    otp = PhoneOTP.objects.filter(phone=phone, used_at__isnull=True).first()
    if otp is None or otp.expires_at < timezone.now():
        raise OTPError("Code expiré. Demandez un nouveau code.")
    # L'essai est compté par un UPDATE conditionnel : même envoyées au même instant,
    # deux requêtes ne peuvent pas dépasser OTP_MAX_ATTEMPTS ni utiliser deux fois le code.
    counted = PhoneOTP.objects.filter(pk=otp.pk, used_at__isnull=True, attempts__lt=OTP_MAX_ATTEMPTS).update(
        attempts=F("attempts") + 1
    )
    if not counted:
        raise OTPError("Trop d'essais. Demandez un nouveau code.")
    if not hmac.compare_digest(otp.code_hash, _hash(phone, (code or "").strip())):
        return False
    return bool(PhoneOTP.objects.filter(pk=otp.pk, used_at__isnull=True).update(used_at=timezone.now()))
