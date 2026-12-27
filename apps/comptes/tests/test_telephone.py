"""Numéros acceptés : vrais mobiles du Burkina et des pays voisins, rien d'autre."""

import pytest
from django.core.cache import cache

from apps.comptes.models import PhoneOTP, User
from apps.comptes.telephone import PhoneError, normalize_phone


@pytest.mark.parametrize(
    ("raw", "region", "expected"),
    [
        ("70 12 34 56", "BF", "+22670123456"),  # Burkina, sans indicatif
        ("+226 60 12 34 56", None, "+22660123456"),
        ("00226 70123456", None, "+22670123456"),
        ("+225 07 12 34 56 78", None, "+2250712345678"),  # Côte d'Ivoire : 10 chiffres
        ("07 12 34 56 78", "CI", "+2250712345678"),
        ("+223 76 12 34 56", None, "+22376123456"),  # Mali
        ("+228 90 12 34 56", None, "+22890123456"),  # Togo
        ("+227 96 12 34 56", None, "+22796123456"),  # Niger
        ("+229 01 97 12 34 56", None, "+2290197123456"),  # Bénin : 10 chiffres
        ("+233 24 123 4567", None, "+233241234567"),  # Ghana
    ],
)
def test_real_mobile_numbers_are_accepted(raw, region, expected):
    assert normalize_phone(raw, region) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "1",
        "abc",
        "70 12 34",  # trop court
        "70 12 34 56 78 90",  # trop long
        "+225 07 12 34 56",  # ancien plan ivoirien à 8 chiffres : n'existe plus
        "+226 10 12 34 56",  # préfixe jamais attribué au Burkina
    ],
)
def test_fake_numbers_are_refused(raw):
    with pytest.raises(PhoneError):
        normalize_phone(raw)


def test_landline_is_refused_because_the_code_goes_by_sms():
    with pytest.raises(PhoneError, match="mobile"):
        normalize_phone("+226 25 30 12 34")


@pytest.mark.parametrize("raw", ["+33 6 12 34 56 78", "+1 202 555 0143", "+234 803 123 4567"])
def test_countries_outside_the_zone_are_refused(raw):
    with pytest.raises(PhoneError, match="uniquement"):
        normalize_phone(raw)


def test_allowed_countries_come_from_settings(settings):
    settings.PHONE_ALLOWED_REGIONS = ["BF"]
    with pytest.raises(PhoneError):
        normalize_phone("+225 07 12 34 56 78")


@pytest.mark.django_db
def test_login_form_refuses_a_fake_number_without_sending_sms(client):
    cache.clear()
    response = client.post("/connexion/sms/", {"country": "BF", "phone": "10 12 34 56"})
    assert response.status_code == 200
    assert "existe pas" in response.content.decode()
    assert not PhoneOTP.objects.exists()


@pytest.mark.django_db
def test_login_form_accepts_an_ivorian_number(client):
    cache.clear()
    User.objects.create_user(phone="+2250712345678")
    response = client.post("/connexion/sms/", {"country": "CI", "phone": "07 12 34 56 78"})
    assert response.status_code == 302
    assert PhoneOTP.objects.filter(phone="+2250712345678").exists()
