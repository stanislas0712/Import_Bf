"""Contrôles de démarrage en production et page simulée absente hors développement."""

import importlib

import pytest
from django.urls import NoReverseMatch, clear_url_caches, reverse

from apps.paiements.checks import payment_settings


@pytest.fixture
def prod(settings):
    settings.IS_PRODUCTION = True
    settings.DEBUG = False
    settings.PAYMENT_PROVIDER = "cinetpay"
    settings.PAYMENT_ALLOW_SIMULATED = False
    settings.SITE_URL = "https://importfaso.bf"
    settings.CINETPAY_API_KEY = "cle"
    settings.CINETPAY_SITE_ID = "site"
    settings.CINETPAY_SECRET_KEY = "secret"
    settings.CINETPAY_MODE = "live"
    settings.CINETPAY_BASE_URL = "https://api-checkout.cinetpay.com/v2"
    return settings


def _codes():
    return {error.id for error in payment_settings(None)}


def test_good_production_settings_pass(prod):
    assert _codes() == set()


@pytest.mark.parametrize(
    ("name", "value", "code"),
    [
        ("DEBUG", True, "paiements.E001"),
        ("PAYMENT_PROVIDER", "simulated", "paiements.E002"),
        ("PAYMENT_ALLOW_SIMULATED", True, "paiements.E003"),
        ("SITE_URL", "http://importfaso.bf", "paiements.E004"),
        ("SITE_URL", "", "paiements.E004"),
        ("CINETPAY_SECRET_KEY", "", "paiements.E005"),
        ("CINETPAY_MODE", "test", "paiements.E006"),
        ("CINETPAY_BASE_URL", "http://api-checkout.cinetpay.com/v2", "paiements.E007"),
    ],
)
def test_dangerous_production_settings_block_the_start(prod, name, value, code):
    setattr(prod, name, value)
    assert code in _codes()


def test_checks_are_silent_outside_production(settings):
    settings.IS_PRODUCTION = False
    settings.PAYMENT_PROVIDER = "simulated"
    assert _codes() == set()


def test_simulated_page_is_not_routed_outside_development(settings):
    import apps.paiements.urls as payment_urls
    import config.urls as root_urls

    settings.DEBUG = False
    settings.PAYMENT_ALLOW_SIMULATED = False
    try:
        importlib.reload(payment_urls)
        importlib.reload(root_urls)
        clear_url_caches()
        with pytest.raises(NoReverseMatch):
            reverse("payments:simulated", args=["IFP0000000000000000"])
    finally:
        settings.PAYMENT_ALLOW_SIMULATED = True
        importlib.reload(payment_urls)
        importlib.reload(root_urls)
        clear_url_caches()
    assert reverse("payments:simulated", args=["IFP0000000000000000"])
