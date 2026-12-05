"""Audit M3 : limites d'envoi de SMS (fraude « SMS pumping »)."""

import pytest
from django.core.cache import cache

from apps.comptes.otp import OTPError, ip_bucket, request_otp


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()


def test_ipv6_addresses_are_grouped_by_64_network():
    assert ip_bucket("2001:db8:1:2::a") == ip_bucket("2001:db8:1:2:ffff:ffff:ffff:ffff")
    assert ip_bucket("2001:db8:1:2::a") != ip_bucket("2001:db8:1:3::a")
    assert ip_bucket("203.0.113.7") == "203.0.113.7"
    assert ip_bucket("::ffff:203.0.113.7") == "203.0.113.7"


@pytest.mark.django_db
def test_rotating_ipv6_addresses_do_not_bypass_the_ip_limit():
    phones = ["+22670111201", "+22670111202", "+22670111203", "+22670111204"]
    for i, phone in enumerate(phones[:3]):
        request_otp(phone, ip=f"2001:db8:aa:bb::{i + 1}")
    with pytest.raises(OTPError):
        request_otp(phones[3], ip="2001:db8:aa:bb::99")


@pytest.mark.django_db
def test_global_hourly_cap_stops_sms_from_many_numbers_and_addresses(settings):
    settings.OTP_GLOBAL_HOURLY_MAX = 5
    for i in range(5):
        request_otp(f"+2267011130{i}", ip=f"203.0.113.{i}")
    with pytest.raises(OTPError, match="saturé"):
        request_otp("+22670111399", ip="198.51.100.1")
