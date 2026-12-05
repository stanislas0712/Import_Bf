import pytest
from django.db.models.query import QuerySet

from apps.accounts.models import PhoneOTP
from apps.accounts.otp import OTP_MAX_ATTEMPTS, OTPError, _hash, verify_otp

PHONE = "+22670111111"


@pytest.fixture
def otp(db):
    from datetime import timedelta

    from django.utils import timezone

    return PhoneOTP.objects.create(
        phone=PHONE, code_hash=_hash(PHONE, "123456"), expires_at=timezone.now() + timedelta(minutes=5)
    )


@pytest.fixture
def stale_reads(monkeypatch):
    """Simule une requête concurrente : le code est lu avant que l'autre requête ne l'ait modifié."""
    real_first = QuerySet.first

    def first(self):
        obj = real_first(self)
        if isinstance(obj, PhoneOTP):
            obj.attempts = 0
        return obj

    monkeypatch.setattr(QuerySet, "first", first)


def test_attempt_limit_holds_under_concurrent_requests(otp, stale_reads):
    PhoneOTP.objects.filter(pk=otp.pk).update(attempts=OTP_MAX_ATTEMPTS)
    with pytest.raises(OTPError, match="Trop d'essais"):
        verify_otp(PHONE, "123456")
    otp.refresh_from_db()
    assert otp.attempts == OTP_MAX_ATTEMPTS


def test_code_cannot_be_used_twice_concurrently(otp, monkeypatch):
    real_first = QuerySet.first
    snapshot = real_first(PhoneOTP.objects.filter(pk=otp.pk))
    assert verify_otp(PHONE, "123456") is True
    # Seconde requête qui avait lu le code avant qu'il ne soit marqué utilisé.
    monkeypatch.setattr(QuerySet, "first", lambda self: snapshot)
    with pytest.raises(OTPError):
        verify_otp(PHONE, "123456")


def test_wrong_codes_are_counted(otp):
    for _ in range(OTP_MAX_ATTEMPTS):
        assert verify_otp(PHONE, "000000") is False
    with pytest.raises(OTPError):
        verify_otp(PHONE, "123456")
